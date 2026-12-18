import os
import sys
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(BASE_DIR, ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from utils import (
    build_fls_headers,
    clean_xml_text,
    create_robust_session,
    ensure_fls_token,
    extract_gizmott_list,
    extract_icon_from_any,
    format_xmltv_date,
    get_tz_from_offset,
    parse_iso_to_tz,
)

DEFAULT_OFFSET = "+0700"
DEFAULT_OUTPUT_EPG = os.path.join(BASE_DIR, "epg.xml")
XML_ENTITIES = {"'": "&apos;", '"': "&quot;"}


def _esc(val: str) -> str:
    return xml_escape(val or "", XML_ENTITIES)


def _get_with_fls_refresh(session, url, token, timeout=15):
    headers = build_fls_headers(token)
    res = session.get(url, headers=headers, timeout=timeout)
    if res.status_code in (401, 403):
        refreshed = ensure_fls_token(session, force_refresh=True)
        if refreshed and refreshed != token:
            token = refreshed
            res = session.get(url, headers=build_fls_headers(token), timeout=timeout)
    return res, token


def _write_xml_atomic(output_path: str, content: str) -> None:
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    tmp_path = f"{output_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.replace(tmp_path, output_path)


def generate_epg(output_path: str = DEFAULT_OUTPUT_EPG):
    session = create_robust_session()
    token = ensure_fls_token(session, force_refresh=False)
    if not token:
        print("Error processing FLS EPG: Failed to obtain access token.")
        return

    tz_jakarta = get_tz_from_offset(DEFAULT_OFFSET)

    try:
        channels_map = {}

        list_res, token = _get_with_fls_refresh(
            session,
            "https://api.gizmott.com/api/v1/fastchannel/list",
            token,
            timeout=15,
        )
        if list_res.status_code == 200:
            for ch in extract_gizmott_list(list_res.json()):
                ch_id = str(ch.get("channel_id") or ch.get("id") or "").strip()
                raw_name = ch.get("show_name") or ch.get("channel_name") or ch.get("name")
                ch_name = clean_xml_text(raw_name)
                icon_url = extract_icon_from_any(
                    ch.get("logo") or ch.get("logo_thumb") or ch.get("icon") or ch.get("thumbnail")
                )
                if ch_id and ch_name:
                    channels_map[ch_id] = {
                        "name": ch_name,
                        "icon": icon_url,
                    }

        schedule_res, token = _get_with_fls_refresh(
            session,
            "https://api.gizmott.com/api/v1/schedule/fastchannelsv2?timezone=Asia%2FJakarta",
            token,
            timeout=20,
        )
        if schedule_res.status_code != 200:
            print(f"Error processing FLS EPG: Schedule HTTP {schedule_res.status_code}")
            return

        schedule_json = schedule_res.json()
        raw_schedules = (
            schedule_json.get("data", {}).get("schedules", [])
            if isinstance(schedule_json.get("data"), dict)
            else []
        )

        valid_programmes = []
        seen_slots = set()

        for entry in raw_schedules:
            if not isinstance(entry, dict):
                continue

            parent_ch_id = str(entry.get("channel_id") or entry.get("id") or "").strip()
            parent_ch_name = clean_xml_text(entry.get("channel_name") or entry.get("show_name") or "")
            parent_icon = extract_icon_from_any(
                entry.get("logo") or entry.get("logo_thumb") or entry.get("icon")
            )

            sub_items = entry.get("schedules") or entry.get("programs")
            items_to_process = (
                sub_items if isinstance(sub_items, list) and sub_items else [entry]
            )

            for item in items_to_process:
                if not isinstance(item, dict):
                    continue

                ch_id = str(item.get("channel_id") or parent_ch_id or "").strip()
                if not ch_id:
                    continue

                if ch_id not in channels_map:
                    fallback_name = (
                        clean_xml_text(item.get("channel_name"))
                        or parent_ch_name
                        or f"Channel {ch_id}"
                    )
                    channels_map[ch_id] = {
                        "name": fallback_name,
                        "icon": parent_icon,
                    }
                elif parent_icon and not channels_map[ch_id].get("icon"):
                    channels_map[ch_id]["icon"] = parent_icon

                start_dt = parse_iso_to_tz(
                    item.get("start") or item.get("starttime"),
                    tz_jakarta,
                )
                stop_dt = parse_iso_to_tz(
                    item.get("end") or item.get("stop") or item.get("endtime"),
                    tz_jakarta,
                )

                if not isinstance(start_dt, datetime) or not isinstance(stop_dt, datetime):
                    continue
                if stop_dt <= start_dt:
                    continue

                title_clean = clean_xml_text(
                    item.get("title") or item.get("video_title") or "Live Event"
                )
                desc_raw = item.get("description") or item.get("video_description") or ""
                desc_clean = clean_xml_text(desc_raw)
                if desc_clean.lower() in ("none", "null"):
                    desc_clean = ""

                start_fmt = format_xmltv_date(start_dt, DEFAULT_OFFSET)
                stop_fmt = format_xmltv_date(stop_dt, DEFAULT_OFFSET)

                dedup_key = (ch_id, start_fmt, stop_fmt, title_clean)
                if dedup_key in seen_slots:
                    continue
                seen_slots.add(dedup_key)

                valid_programmes.append(
                    {
                        "channel": ch_id,
                        "start": start_fmt,
                        "stop": stop_fmt,
                        "title": _esc(title_clean),
                        "desc": _esc(desc_clean),
                    }
                )

        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<tv generator-info-name="FLS-EPG">',
        ]

        for ch_id in sorted(
            channels_map.keys(),
            key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else x),
        ):
            ch_info = channels_map[ch_id]
            ch_id_esc = _esc(ch_id)
            ch_name_esc = _esc(ch_info["name"])
            icon_esc = _esc(ch_info.get("icon") or "")

            lines.append(f'  <channel id="{ch_id_esc}">')
            lines.append(f'    <display-name lang="en">{ch_name_esc}</display-name>')
            if icon_esc:
                lines.append(f'    <icon src="{icon_esc}" />')
            lines.append("  </channel>")

        for prog in valid_programmes:
            ch_esc = _esc(prog["channel"])
            lines.append(
                f'  <programme start="{_esc(prog["start"])}" stop="{_esc(prog["stop"])}" channel="{ch_esc}">'
            )
            lines.append(f'    <title lang="en">{prog["title"]}</title>')
            if prog["desc"]:
                lines.append(f'    <desc lang="en">{prog["desc"]}</desc>')
            lines.append("  </programme>")

        lines.append("</tv>")
        _write_xml_atomic(output_path, "\n".join(lines) + "\n")

        print(
            f"FLS EPG Success! Channels: {len(channels_map)}, Total programs: {len(valid_programmes)}"
        )
    except Exception as e:
        print(f"Error processing FLS EPG: {e}")


if __name__ == "__main__":
    generate_epg()

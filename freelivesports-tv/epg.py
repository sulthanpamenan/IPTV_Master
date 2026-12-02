import html
import os
import sys
from datetime import datetime

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from utils import (
    authenticate_fls_guest,
    clean_xml_text,
    create_robust_session,
    extract_icon_from_any,
    format_xmltv_date,
    get_tz_from_offset,
    parse_iso_to_tz,
)

DEFAULT_OFFSET = "+0700"
DEFAULT_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"


def _build_headers(token: str) -> dict:
    return {
        "accept": "application/json, text/plain, */*",
        "accept-language": "id,en-US;q=0.9,en;q=0.8",
        "access-control-allow-origin": "true",
        "access-token": token,
        "channelid": os.getenv("FLS_CHANNEL_ID", "516"),
        "country_code": os.getenv("FLS_COUNTRY_CODE", "ID"),
        "crossorigin": "true",
        "dev_id": os.getenv("FLS_DEV_ID", "a3ff392a7495d3a3c5d5c2129d2405b9"),
        "device_type": "web",
        "ip": os.getenv("FLS_IP", "103.150.218.78"),
        "origin": "https://freelivesports.tv",
        "pubid": os.getenv("FLS_PUB_ID", "50183"),
        "referer": "https://freelivesports.tv/",
        "uid": os.getenv("FLS_UID", "10705924"),
        "user-agent": os.getenv("FLS_USER_AGENT", DEFAULT_USER_AGENT),
    }


def _extract_list_payload(payload) -> list:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in ("channels", "items", "list", "schedules"):
                if isinstance(data.get(key), list):
                    return data[key]
    return []


def generate_epg(output_path: str = "epg.xml"):
    session = create_robust_session()
    token = os.getenv("GIZMOTT_ACCESS_TOKEN") or authenticate_fls_guest(session)
    if not token:
        print("Error processing FLS EPG: Failed to obtain access token.")
        return

    headers = _build_headers(token)
    tz_jakarta = get_tz_from_offset(DEFAULT_OFFSET)

    try:
        channels_map = {}

        list_res = session.get(
            "https://api.gizmott.com/api/v1/fastchannel/list",
            headers=headers,
            timeout=15,
        )
        if list_res.status_code == 200:
            for ch in _extract_list_payload(list_res.json()):
                if not isinstance(ch, dict):
                    continue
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

        schedule_res = session.get(
            "https://api.gizmott.com/api/v1/schedule/fastchannelsv2?timezone=Asia%2FJakarta",
            headers=headers,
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
            if isinstance(sub_items, list) and sub_items:
                items_to_process = sub_items
            else:
                items_to_process = [entry]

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
                        "title": html.escape(title_clean),
                        "desc": html.escape(desc_clean),
                    }
                )

        out_dir = os.path.dirname(output_path)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)

        with open(output_path, "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="FLS-EPG">\n')

            for ch_id in sorted(channels_map.keys(), key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else x)):
                ch_info = channels_map[ch_id]
                ch_id_esc = html.escape(ch_id)
                ch_name_esc = html.escape(ch_info["name"])
                icon_esc = html.escape(ch_info.get("icon") or "")

                f.write(f'  <channel id="{ch_id_esc}">\n')
                f.write(f'    <display-name lang="en">{ch_name_esc}</display-name>\n')
                if icon_esc:
                    f.write(f'    <icon src="{icon_esc}" />\n')
                f.write("  </channel>\n")

            for prog in valid_programmes:
                ch_esc = html.escape(prog["channel"])
                f.write(
                    f'  <programme start="{prog["start"]}" stop="{prog["stop"]}" channel="{ch_esc}">\n'
                )
                f.write(f'    <title lang="en">{prog["title"]}</title>\n')
                if prog["desc"]:
                    f.write(f'    <desc lang="en">{prog["desc"]}</desc>\n')
                f.write("  </programme>\n")

            f.write("</tv>\n")

        print(
            f"FLS EPG Success! Channels: {len(channels_map)}, Total programs: {len(valid_programmes)}"
        )
    except Exception as e:
        print(f"Error processing FLS EPG: {e}")


if __name__ == "__main__":
    generate_epg()

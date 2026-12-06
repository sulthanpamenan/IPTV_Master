import html
import json
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from utils import (
    build_sequential_slots,
    clean_text_str,
    clean_url_str,
    clean_xml_text,
    create_robust_session,
    extract_icon_from_any,
    format_offset_str,
    format_xmltv_date,
    get_now_in_channel_tz,
    get_tz_from_offset,
)

CNBC_TARGET = {
    "id": "CNBCIndonesia.id",
    "name": "CNBC Indonesia",
    "url": "https://www.cnbcindonesia.com/tv",
    "utc_offset": "+0700",
}

OUTPUT_PATH = BASE_DIR / "transmedia" / "epg_cnbc.xml"

CNBC_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36",
    "Accept": "application/json, text/html, */*;q=0.8",
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
}

TIME_RANGE_RE = re.compile(r"([0-2]?\d[:.][0-5]\d)\s*(?:-|–|—|s/d|to)\s*([0-2]?\d[:.][0-5]\d)")
SINGLE_TIME_RE = re.compile(r"\b([0-2]?\d[:.][0-5]\d)\b")


def _extract_widget_html(raw_text):
    if not raw_text:
        return ""
    stripped = raw_text.strip()
    if stripped.startswith("{"):
        try:
            payload = json.loads(stripped)
            if isinstance(payload, dict):
                content = payload.get("content")
                if isinstance(content, str) and content.strip():
                    return content
                data = payload.get("data")
                if isinstance(data, dict) and isinstance(data.get("content"), str):
                    return data["content"]
        except json.JSONDecodeError:
            pass
    return raw_text


def _parse_hhmm_norm(raw_t):
    if not raw_t:
        return None
    norm = str(raw_t).strip().replace(".", ":")
    parts = norm.split(":")
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        return None
    h, m = int(parts[0]), int(parts[1])
    if 0 <= h <= 23 and 0 <= m <= 59:
        return f"{h:02d}:{m:02d}"
    return None


def _parse_cnbc_schedule_html(html_text, today_str, tz_info, offset_str, epg_id):
    if not html_text:
        return []

    soup = BeautifulSoup(html_text, "html.parser")
    slides = soup.select(
        ".swiper-slide, .timeline .swiper-slide, [class*='schedule'] .swiper-slide"
    )
    if not slides:
        slides = soup.select(".swiper-wrapper > div")

    raw_entries = []
    for slide in slides:
        spans = slide.find_all("span")
        parts_text = []

        for sp in spans:
            txt = clean_text_str(sp.get_text(" ", strip=True))
            if not txt:
                for attr in (
                    "data-title",
                    "data-time",
                    "data-schedule",
                    "data-before",
                    "title",
                    "aria-label",
                ):
                    attr_val = clean_text_str(sp.get(attr) or "")
                    if attr_val:
                        txt = attr_val
                        break
            if txt and txt not in parts_text:
                parts_text.append(txt)

        if not parts_text:
            slide_txt = clean_text_str(slide.get_text(" ", strip=True))
            if slide_txt:
                parts_text.append(slide_txt)

        combined = " | ".join(parts_text)
        if not combined:
            continue

        start_str = None
        end_str = None
        range_match = TIME_RANGE_RE.search(combined)
        if range_match:
            start_str = _parse_hhmm_norm(range_match.group(1))
            end_str = _parse_hhmm_norm(range_match.group(2))
            combined_no_time = TIME_RANGE_RE.sub(" ", combined)
        else:
            single_match = SINGLE_TIME_RE.search(combined)
            if single_match:
                start_str = _parse_hhmm_norm(single_match.group(1))
                combined_no_time = SINGLE_TIME_RE.sub(" ", combined, count=1)
            else:
                combined_no_time = combined

        if not start_str:
            continue

        title_candidate = re.sub(r"\s*\|\s*", " ", combined_no_time)
        title_candidate = re.sub(
            r"\b(WIB|WITA|WIT|LIVE)\b", "", title_candidate, flags=re.IGNORECASE
        )
        title_clean = clean_xml_text(html.unescape(title_candidate)).strip(" -–—|:")
        if not title_clean or len(title_clean) < 2:
            continue

        try:
            start_dt = datetime.strptime(
                f"{today_str} {start_str}", "%Y-%m-%d %H:%M"
            ).replace(tzinfo=tz_info)
            explicit_end_dt = None
            if end_str:
                e_h, e_m = map(int, end_str.split(":"))
                explicit_end_dt = datetime(
                    start_dt.year,
                    start_dt.month,
                    start_dt.day,
                    e_h,
                    e_m,
                    tzinfo=tz_info,
                )
                if explicit_end_dt <= start_dt:
                    explicit_end_dt += timedelta(days=1)
        except ValueError:
            continue

        raw_entries.append(
            {
                "start_dt": start_dt,
                "explicit_end_dt": explicit_end_dt,
                "title": title_clean,
            }
        )

    programmes = []
    seen_keys = set()

    for start_dt, stop_dt, item in build_sequential_slots(
        raw_entries,
        get_start_dt=lambda x: x["start_dt"],
        get_explicit_end_dt=lambda x, _: x["explicit_end_dt"],
    ):
        start_fmt = format_xmltv_date(start_dt, offset_str)
        stop_fmt = format_xmltv_date(stop_dt, offset_str)
        dedup_key = (start_fmt, item["title"].lower())
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        programmes.append(
            {
                "channel": epg_id,
                "start": start_fmt,
                "stop": stop_fmt,
                "title": item["title"],
                "desc": "",
                "lang": "id",
            }
        )

    return programmes


def _parse_cnbc_detail_html(detail_html, today_str, tz_info, offset_str, epg_id):
    if not detail_html:
        return []

    soup = BeautifulSoup(detail_html, "html.parser")
    text_blob = clean_text_str(soup.get_text(" ", strip=True))
    if not text_blob:
        return []

    range_match = TIME_RANGE_RE.search(text_blob)
    if not range_match:
        return []

    start_str = _parse_hhmm_norm(range_match.group(1))
    end_str = _parse_hhmm_norm(range_match.group(2))
    if not start_str:
        return []

    title_part = TIME_RANGE_RE.sub(" ", text_blob)
    title_part = re.sub(r"\b(LIVE|WIB|WITA|WIT)\b", "", title_part, flags=re.IGNORECASE)
    title_clean = clean_xml_text(html.unescape(title_part)).strip(" -–—|:")
    if not title_clean:
        return []

    try:
        start_dt = datetime.strptime(f"{today_str} {start_str}", "%Y-%m-%d %H:%M").replace(
            tzinfo=tz_info
        )
        if end_str:
            e_h, e_m = map(int, end_str.split(":"))
            stop_dt = datetime(
                start_dt.year, start_dt.month, start_dt.day, e_h, e_m, tzinfo=tz_info
            )
            if stop_dt <= start_dt:
                stop_dt += timedelta(days=1)
        else:
            stop_dt = start_dt + timedelta(minutes=30)
    except ValueError:
        return []

    return [
        {
            "channel": epg_id,
            "start": format_xmltv_date(start_dt, offset_str),
            "stop": format_xmltv_date(stop_dt, offset_str),
            "title": title_clean,
            "desc": "",
            "lang": "id",
        }
    ]


def fetch_epg_cnbc_indonesia(target=CNBC_TARGET):
    epg_id = target.get("id", "CNBCIndonesia.id")
    ch_name = target.get("name", "CNBC Indonesia")
    offset_str = format_offset_str(target.get("utc_offset", "+0700"))
    tz_info = get_tz_from_offset(offset_str)
    today_str = get_now_in_channel_tz(offset_str).strftime("%Y-%m-%d")

    session = create_robust_session(CNBC_HEADERS)
    page_url = target.get("url", "https://www.cnbcindonesia.com/tv")

    ch_icon = ""
    schedule_html = ""
    detail_html = ""

    try:
        res_main = session.get(
            page_url,
            headers={
                "Referer": "https://www.cnbcindonesia.com/",
                "Cache-Control": "no-cache",
            },
            timeout=15,
        )
        if res_main.status_code == 200 and res_main.text:
            main_soup = BeautifulSoup(res_main.text, "html.parser")
            logo_el = main_soup.select_one(
                "header img[src*='cnbc' i], img[alt*='cnbc' i]"
            )
            if logo_el:
                ch_icon = extract_icon_from_any(
                    logo_el.get("src") or logo_el.get("data-src") or ""
                )
            if not ch_icon:
                og_img = main_soup.find("meta", property="og:image")
                if og_img:
                    ch_icon = extract_icon_from_any(og_img.get("content") or "")

        ajax_headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": page_url,
            "Cache-Control": "no-cache",
        }

        res_sched = session.get(
            "https://www.cnbcindonesia.com/widget/tv_schedule/",
            headers=ajax_headers,
            timeout=15,
        )
        if res_sched.status_code == 200 and res_sched.text:
            schedule_html = _extract_widget_html(res_sched.text)

        res_detail = session.get(
            "https://www.cnbcindonesia.com/widget/detail_tv_schedule/",
            headers=ajax_headers,
            timeout=15,
        )
        if res_detail.status_code == 200 and res_detail.text:
            detail_html = _extract_widget_html(res_detail.text)

        programmes = _parse_cnbc_schedule_html(
            schedule_html, today_str, tz_info, offset_str, epg_id
        )

        live_items = _parse_cnbc_detail_html(
            detail_html, today_str, tz_info, offset_str, epg_id
        )
        if not programmes and live_items:
            programmes = live_items
        elif live_items:
            existing_starts = {p["start"] for p in programmes}
            for lv in live_items:
                if lv["start"] not in existing_starts:
                    programmes.append(lv)
            programmes.sort(key=lambda x: x["start"])

        print(f"[✓] {ch_name}: Successfully loaded {len(programmes)} programs.")
    except Exception as e:
        print(f"[!] {ch_name} Error: {e}")
        programmes = []

    ch_obj = {"id": epg_id, "name": ch_name}
    if clean_url_str(ch_icon):
        ch_obj["icon"] = clean_url_str(ch_icon)

    return [ch_obj], programmes


def write_cnbc_xmltv(channels, programmes, output_path=OUTPUT_PATH):
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    if not programmes:
        print(f"[!] No CNBC programmes fetched; keeping existing {out_file} if present.")
        return

    tv_elem = ET.Element("tv", {"generator-info-name": "CNBC Indonesia epg_cnbc Generator"})

    for ch in channels:
        c_elem = ET.SubElement(tv_elem, "channel", id=ch["id"])
        ET.SubElement(c_elem, "display-name").text = clean_text_str(ch["name"])
        if ch.get("icon"):
            ET.SubElement(c_elem, "icon", src=ch["icon"])

    for p in programmes:
        p_elem = ET.SubElement(
            tv_elem,
            "programme",
            {
                "start": p["start"],
                "stop": p["stop"],
                "channel": p["channel"],
            },
        )
        ET.SubElement(p_elem, "title", lang=p.get("lang", "id")).text = clean_xml_text(
            p["title"]
        )
        if p.get("desc"):
            ET.SubElement(p_elem, "desc", lang=p.get("lang", "id")).text = clean_xml_text(
                p["desc"]
            )

    try:
        ET.indent(tv_elem, space="  ")
    except AttributeError:
        pass

    tmp_file = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(out_file.parent),
            prefix=f".{out_file.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_file = Path(tf.name)
            ET.ElementTree(tv_elem).write(tf, encoding="utf-8", xml_declaration=True)
        os.replace(tmp_file, out_file)
        print(f"[✓] Wrote {out_file} with {len(programmes)} programmes.")
    except Exception:
        if tmp_file and tmp_file.exists():
            try:
                tmp_file.unlink()
            except OSError:
                pass
        raise


if __name__ == "__main__":
    chs, progs = fetch_epg_cnbc_indonesia(CNBC_TARGET)
    write_cnbc_xmltv(chs, progs, OUTPUT_PATH)

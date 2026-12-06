import html
import json
import logging
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

import cloudscraper
from bs4 import BeautifulSoup

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from utils import (
    build_sequential_slots,
    clean_xml_text,
    create_robust_session,
    format_xmltv_date,
    get_now_in_channel_tz,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()],
)

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
UTC_OFFSET = "+0700"
OUTPUT_PATH = Path("transmedia/epg.xml")


def _parse_hhmm(time_str):
    if not time_str:
        return None
    match = re.match(r"^(\d{1,2}):(\d{2})$", str(time_str).strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def _build_start_dt(date_str, time_str, tz_info):
    parsed = _parse_hhmm(time_str)
    if not parsed:
        return None
    try:
        p_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return None
    hour, minute = parsed
    return datetime(p_date.year, p_date.month, p_date.day, hour, minute, tzinfo=tz_info)


def _build_end_dt(date_str, time_str, start_dt, tz_info):
    parsed = _parse_hhmm(time_str)
    if not parsed or not start_dt:
        return None
    hour, minute = parsed
    end_dt = datetime(
        start_dt.year, start_dt.month, start_dt.day, hour, minute, tzinfo=tz_info
    )
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    return end_dt


def _target_dates(days_ahead=2, utc_offset=UTC_OFFSET):
    now_local = get_now_in_channel_tz(utc_offset)
    count = max(1, int(days_ahead))
    return [
        (now_local + timedelta(days=offset)).strftime("%Y-%m-%d")
        for offset in range(count)
    ]


def get_transtv_multi_day_schedule(days_ahead=2, session=None):
    target_dates = set(_target_dates(days_ahead))
    programs = []
    active_session = session or create_robust_session()

    url = "https://www.transtv.co.id/schedule"
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,image/apng,*/*;q=0.8"
        ),
        "Referer": "https://www.transtv.co.id/",
    }

    try:
        response = active_session.get(url, headers=headers, timeout=15)
        if response.status_code != 200:
            logging.warning(
                f"Failed to access Trans TV schedule ({response.status_code})"
            )
            return programs

        soup = BeautifulSoup(response.text, "html.parser")
        for date_str in sorted(target_dates):
            date_section = soup.find("section", id=date_str)
            if not date_section:
                logging.warning(f"Trans TV schedule section not found for {date_str}")
                continue

            for prog in date_section.find_all("div", class_="sche__programsList"):
                time_elem = prog.find("h6")
                title_elem = prog.find("a")

                time_text = time_elem.get_text(strip=True) if time_elem else ""
                raw_title = title_elem.get_text(strip=True) if title_elem else ""
                link = title_elem.get("href", "").strip() if title_elem else ""

                if not _parse_hhmm(time_text):
                    continue

                clean_title = clean_xml_text(html.unescape(raw_title)).upper()
                if clean_title:
                    programs.append(
                        {
                            "date": date_str,
                            "start": time_text,
                            "end": "",
                            "title": clean_title,
                            "link": link,
                            "desc": "",
                            "category": "General",
                        }
                    )
    except Exception as e:
        logging.error(f"Error while parsing Trans TV schedule: {e}")

    return programs


def _extract_sevenhub_build_id(scraper, base_url="https://sevenhub.id/live"):
    res_main = scraper.get(base_url, timeout=15)
    if res_main.status_code != 200:
        return None, None

    soup = BeautifulSoup(res_main.text, "html.parser")
    script_tag = soup.find("script", id="__NEXT_DATA__")
    if script_tag and script_tag.string:
        try:
            next_data = json.loads(script_tag.string)
            return next_data.get("buildId"), next_data
        except Exception:
            pass

    match = re.search(r'"buildId"\s*:\s*"([^"]+)"', res_main.text)
    return (match.group(1) if match else None), None


def get_trans7_multi_day_schedule(days_ahead=2):
    all_programs = []
    target_dates = set(_target_dates(days_ahead))
    scraper = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "mobile": False}
    )
    scraper.headers.update({"User-Agent": USER_AGENT, "Referer": "https://sevenhub.id/"})

    try:
        logging.info("Fetching Trans 7 schedule data from sevenhub.id...")
        build_id, embedded_next_data = _extract_sevenhub_build_id(scraper)

        schedules_data = {}
        if build_id:
            data_url = f"https://sevenhub.id/_next/data/{build_id}/live.json"
            res = scraper.get(data_url, timeout=15)
            if res.status_code == 200:
                schedules_data = (
                    res.json().get("pageProps", {}).get("schedules", {}) or {}
                )

        if not schedules_data and isinstance(embedded_next_data, dict):
            schedules_data = (
                embedded_next_data.get("props", {})
                .get("pageProps", {})
                .get("schedules", {})
                or {}
            )

        day_blocks = []
        week_schedules = schedules_data.get("weekSchedules", {}).get("data", [])
        if isinstance(week_schedules, list):
            for entry in week_schedules:
                if isinstance(entry, dict):
                    d_str = entry.get("date_schedule_tv") or entry.get("date_schedule")
                    items = entry.get("data_schedule_tv") or entry.get("data_schedule")
                    if d_str and isinstance(items, list):
                        day_blocks.append((d_str, items))

        main_sched = schedules_data.get("data", {})
        if isinstance(main_sched, dict):
            d_str = main_sched.get("date_schedule") or main_sched.get("date_schedule_tv")
            items = main_sched.get("data_schedule") or main_sched.get("data_schedule_tv")
            if d_str and isinstance(items, list) and not any(b[0] == d_str for b in day_blocks):
                day_blocks.append((d_str, items))

        for date_str, schedule_list in day_blocks:
            if date_str not in target_dates:
                continue
            for item in schedule_list:
                if not isinstance(item, dict):
                    continue
                raw_title = item.get("program", "")
                start_time = str(item.get("time_start", "")).strip()
                end_time = str(item.get("time_end", "")).strip()

                if not _parse_hhmm(start_time):
                    continue

                clean_title = clean_xml_text(html.unescape(raw_title)).upper()
                if clean_title:
                    all_programs.append(
                        {
                            "date": date_str,
                            "start": start_time,
                            "end": end_time if _parse_hhmm(end_time) else "",
                            "title": clean_title,
                            "desc": "",
                            "category": "General",
                        }
                    )
    except Exception as e:
        logging.error(f"Error in Trans 7 Multi-Day EPG: {e}")

    return all_programs


def get_20detik_channel_schedule(page_url, days_ahead=2, session=None):
    all_programs = []
    dates = _target_dates(days_ahead)
    active_session = session or create_robust_session()
    headers = {
        "User-Agent": USER_AGENT,
        "Referer": "https://20.detik.com/",
    }

    try:
        res = active_session.get(page_url, headers=headers, timeout=15)
        if res.status_code != 200:
            logging.warning(f"Failed to fetch {page_url}, status code: {res.status_code}")
            return all_programs

        soup = BeautifulSoup(res.text, "html.parser")
        for day_idx, date_str in enumerate(dates, start=1):
            tab_div = soup.find("div", id=f"j{day_idx}-ttv")
            if not tab_div:
                continue

            for item in tab_div.find_all("div", class_="jadwal-tv-timeline__item"):
                cols = item.find_all("div", recursive=False)
                if len(cols) < 2:
                    continue

                time_range = clean_xml_text(cols[0].get_text())
                raw_title = clean_xml_text(html.unescape(cols[1].get_text()))

                if not raw_title or "tidak ada informasi jadwal" in raw_title.lower():
                    continue

                start_time = ""
                end_time = ""
                match = re.search(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", time_range)
                if match:
                    start_time, end_time = match.group(1), match.group(2)
                else:
                    m_start = re.search(r"(\d{1,2}:\d{2})", time_range)
                    if m_start:
                        start_time = m_start.group(1)

                if _parse_hhmm(start_time):
                    all_programs.append(
                        {
                            "date": date_str,
                            "start": start_time,
                            "end": end_time if _parse_hhmm(end_time) else "",
                            "title": raw_title.upper(),
                            "desc": "",
                            "category": "News & Opinion",
                        }
                    )
    except Exception as e:
        logging.error(f"Error parsing 20Detik schedule from {page_url}: {e}")

    return all_programs


def _programs_to_slots(progs, tz_info):
    grouped_by_date = {}
    for p in progs:
        d_str = p.get("date")
        if not d_str:
            continue
        grouped_by_date.setdefault(d_str, []).append(p)

    all_slots = []
    for d_str in sorted(grouped_by_date.keys()):
        day_progs = grouped_by_date[d_str]

        def get_start(item):
            return _build_start_dt(d_str, item.get("start"), tz_info)

        def get_explicit_end(item, adj_start):
            end_str = item.get("end")
            if not end_str:
                return None
            return _build_end_dt(d_str, end_str, adj_start, tz_info)

        day_slots = build_sequential_slots(
            day_progs,
            get_start_dt=get_start,
            get_explicit_end_dt=get_explicit_end,
            default_duration=timedelta(hours=1),
        )
        all_slots.extend(day_slots)

    return all_slots


def build_xmltv(schedules_by_channel, output_path=OUTPUT_PATH):
    tv = ET.Element("tv", {"generator-info-name": "Transmedia EPG Generator"})
    channels_data = [
        {"id": "transtv", "name": "Trans TV"},
        {"id": "trans7", "name": "Trans 7"},
        {"id": "cnntv", "name": "CNN Indonesia"},
        {"id": "cnbctv", "name": "CNBC Indonesia"},
    ]

    for ch in channels_data:
        channel_elem = ET.SubElement(tv, "channel", {"id": ch["id"]})
        ET.SubElement(channel_elem, "display-name").text = ch["name"]

    tz_info = get_now_in_channel_tz(UTC_OFFSET).tzinfo
    total_programmes = 0

    for ch in channels_data:
        ch_id = ch["id"]
        progs = schedules_by_channel.get(ch_id, [])
        slots = _programs_to_slots(progs, tz_info)
        total_programmes += len(slots)
        logging.info(f"Channel '{ch_id}': {len(slots)} programme slots generated")

        for start_dt, stop_dt, p in slots:
            prog_elem = ET.SubElement(
                tv,
                "programme",
                {
                    "start": format_xmltv_date(start_dt, UTC_OFFSET),
                    "stop": format_xmltv_date(stop_dt, UTC_OFFSET),
                    "channel": ch_id,
                },
            )
            ET.SubElement(prog_elem, "title", {"lang": "id"}).text = p["title"]
            if p.get("desc"):
                ET.SubElement(prog_elem, "desc", {"lang": "id"}).text = p["desc"]
            ET.SubElement(prog_elem, "category", {"lang": "id"}).text = p.get(
                "category", "General"
            )

    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    tree = ET.ElementTree(tv)
    try:
        ET.indent(tree, space="  ")
    except AttributeError:
        pass

    tree.write(out_file, encoding="utf-8", xml_declaration=True)
    logging.info(f"{out_file} successfully created ({total_programmes} programmes total).")


if __name__ == "__main__":
    shared_session = create_robust_session()
    schedules = {
        "transtv": get_transtv_multi_day_schedule(days_ahead=2, session=shared_session),
        "trans7": get_trans7_multi_day_schedule(days_ahead=2),
        "cnntv": get_20detik_channel_schedule(
            "https://20.detik.com/live/cnn-tv", days_ahead=2, session=shared_session
        ),
        "cnbctv": get_20detik_channel_schedule(
            "https://20.detik.com/live/cnbc-tv", days_ahead=2, session=shared_session
        ),
    }
    build_xmltv(schedules, OUTPUT_PATH)

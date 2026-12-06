import html
import json
import logging
import os
import random
import re
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

import cloudscraper
from bs4 import BeautifulSoup
from requests.exceptions import RequestException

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
DEFAULT_TIMEOUT = 15
DEFAULT_MAX_RETRIES = 3
RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}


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
    return datetime(
        p_date.year, p_date.month, p_date.day, hour, minute, tzinfo=tz_info
    )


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


def _is_challenge_page(text):
    if not text:
        return True
    sample = text[:2000].lower()
    markers = (
        "just a moment...",
        "cf-browser-verification",
        "enable javascript and cookies to continue",
        "attention required! | cloudflare",
    )
    return any(m in sample for m in markers)


def _fetch_with_retry(
    fetcher,
    url,
    *,
    headers=None,
    timeout=DEFAULT_TIMEOUT,
    max_retries=DEFAULT_MAX_RETRIES,
    backoff_base=1.5,
    reject_challenge=False,
):
    last_exc = None
    attempts = max(1, int(max_retries))

    for attempt in range(1, attempts + 1):
        try:
            kwargs = {"timeout": timeout}
            if headers is not None:
                kwargs["headers"] = headers

            res = fetcher.get(url, **kwargs)
            status = getattr(res, "status_code", None)

            if status == 200:
                body = getattr(res, "text", "") or ""
                if reject_challenge and _is_challenge_page(body):
                    raise RuntimeError(f"Challenge/blocked response received from {url}")
                return res

            if status in RETRYABLE_STATUS_CODES:
                raise RuntimeError(f"Retryable HTTP {status} for {url}")

            logging.warning(f"Non-retryable HTTP {status} for {url}")
            return res

        except (RequestException, RuntimeError, OSError) as exc:
            last_exc = exc
            if attempt >= attempts:
                break
            sleep_for = (backoff_base ** (attempt - 1)) + random.uniform(0.2, 0.8)
            logging.warning(
                f"Attempt {attempt}/{attempts} failed for {url}: {exc}. "
                f"Retrying in {sleep_for:.1f}s..."
            )
            time.sleep(sleep_for)

    if last_exc:
        logging.error(f"All {attempts} attempts failed for {url}: {last_exc}")
    return None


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
        response = _fetch_with_retry(
            active_session,
            url,
            headers=headers,
            timeout=DEFAULT_TIMEOUT,
            max_retries=DEFAULT_MAX_RETRIES,
        )
        if not response or response.status_code != 200:
            logging.warning("Failed to access Trans TV schedule after retries")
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
    res_main = _fetch_with_retry(
        scraper,
        base_url,
        timeout=DEFAULT_TIMEOUT,
        max_retries=DEFAULT_MAX_RETRIES,
        reject_challenge=True,
    )
    if not res_main or res_main.status_code != 200:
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


def _extract_sevenhub_day_blocks(schedules_data):
    day_blocks = []
    if not isinstance(schedules_data, dict):
        return day_blocks

    week_schedules = schedules_data.get("weekSchedules", {}).get("data", [])
    if isinstance(week_schedules, list):
        for entry in week_schedules:
            if isinstance(entry, dict):
                d_str = entry.get("date_schedule_tv") or entry.get("date_schedule")
                items = entry.get("data_schedule_tv") or entry.get("data_schedule")
                if d_str and isinstance(items, list):
                    day_blocks.append((str(d_str).strip(), items))

    main_sched = schedules_data.get("data", {})
    if isinstance(main_sched, dict):
        d_str = main_sched.get("date_schedule") or main_sched.get("date_schedule_tv")
        items = main_sched.get("data_schedule") or main_sched.get("data_schedule_tv")
        if (
            d_str
            and isinstance(items, list)
            and not any(b[0] == str(d_str).strip() for b in day_blocks)
        ):
            day_blocks.append((str(d_str).strip(), items))

    return day_blocks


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
            res = _fetch_with_retry(
                scraper,
                data_url,
                timeout=DEFAULT_TIMEOUT,
                max_retries=DEFAULT_MAX_RETRIES,
                reject_challenge=True,
            )
            if res and res.status_code == 200:
                try:
                    schedules_data = (
                        res.json().get("pageProps", {}).get("schedules", {}) or {}
                    )
                except ValueError as exc:
                    logging.warning(f"Invalid JSON from sevenhub live.json: {exc}")

        if not schedules_data and isinstance(embedded_next_data, dict):
            schedules_data = (
                embedded_next_data.get("props", {})
                .get("pageProps", {})
                .get("schedules", {})
                or {}
            )

        for date_str, schedule_list in _extract_sevenhub_day_blocks(schedules_data):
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
        res = _fetch_with_retry(
            active_session,
            page_url,
            headers=headers,
            timeout=DEFAULT_TIMEOUT,
            max_retries=DEFAULT_MAX_RETRIES,
        )
        if not res or res.status_code != 200:
            logging.warning(f"Failed to fetch {page_url} after retries")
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


def fetch_all_schedules(days_ahead=2, session=None, max_workers=4):
    shared_session = session or create_robust_session()
    tasks = {
        "transtv": lambda: get_transtv_multi_day_schedule(
            days_ahead=days_ahead, session=shared_session
        ),
        "trans7": lambda: get_trans7_multi_day_schedule(days_ahead=days_ahead),
        "cnntv": lambda: get_20detik_channel_schedule(
            "https://20.detik.com/live/cnn-tv",
            days_ahead=days_ahead,
            session=shared_session,
        ),
        "cnbctv": lambda: get_20detik_channel_schedule(
            "https://20.detik.com/live/cnbc-tv",
            days_ahead=days_ahead,
            session=shared_session,
        ),
    }

    results = {ch_id: [] for ch_id in tasks}
    workers = max(1, min(int(max_workers), len(tasks)))

    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_ch = {
            executor.submit(fn): ch_id for ch_id, fn in tasks.items()
        }
        for future in as_completed(future_to_ch):
            ch_id = future_to_ch[future]
            try:
                progs = future.result()
                results[ch_id] = progs if isinstance(progs, list) else []
                logging.info(
                    f"Fetched {len(results[ch_id])} raw entries for '{ch_id}'"
                )
            except Exception as exc:
                logging.error(f"Worker failed for '{ch_id}': {exc}")
                results[ch_id] = []

    return results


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

    if total_programmes == 0:
        logging.warning(
            f"Generated 0 programmes total; keeping existing {out_file} if present."
        )
        return

    tree = ET.ElementTree(tv)
    try:
        ET.indent(tree, space="  ")
    except AttributeError:
        pass

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(out_file.parent),
            prefix=f".{out_file.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tree.write(tmp_file, encoding="utf-8", xml_declaration=True)

        os.replace(tmp_path, out_file)
        logging.info(
            f"{out_file} successfully created ({total_programmes} programmes total)."
        )
    except Exception as exc:
        logging.error(f"Failed writing XMLTV to {out_file}: {exc}")
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


if __name__ == "__main__":
    schedules = fetch_all_schedules(days_ahead=2, max_workers=4)
    build_xmltv(schedules, OUTPUT_PATH)

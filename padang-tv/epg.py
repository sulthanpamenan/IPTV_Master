import os
import re
import sys
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(BASE_DIR, ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from utils import (
    DEFAULT_USER_AGENT,
    build_sequential_slots,
    clean_xml_text,
    create_robust_session,
    format_xmltv_date,
    get_now_in_channel_tz,
    get_tz_from_offset,
)

SCHEDULE_URL = "https://padangtv.id/schedule/"
CHANNEL_ID = "PadangTV.id"
CHANNEL_NAME = "Padang TV"
LOGO_URL = "https://padangtv.id/wp-content/uploads/2020/07/logo1-e1595189708614.png"
OUTPUT_EPG = os.path.join(BASE_DIR, "epg.xml")
TZ_OFFSET = "+0700"

TIME_PATTERN = re.compile(r"\b([0-2]?\d[:.][0-5]\d)\b")

FALLBACK_PROGRAMS = [
    {"time": "05:00", "title": "Salingka Minang Morning", "desc": "Program musik dan sajian kebudayaan khas Minangkabau.", "category": "Music / Culture"},
    {"time": "06:00", "title": "Detak Sumbar Pagi", "desc": "Sajikan berita terkini, hangat, dan terpercaya seputar Sumatera Barat.", "category": "News"},
    {"time": "07:30", "title": "Lagu Minang Hits", "desc": "Kumpulan video musik Minang terbaik dan terpopuler.", "category": "Music"},
    {"time": "09:00", "title": "Dapur Kita", "desc": "Acara kuliner khas Minang dan nusantara.", "category": "Lifestyle / Cooking"},
    {"time": "11:00", "title": "Info Publik", "desc": "Informasi seputar pelayanan publik dan kebijakan daerah.", "category": "Documentary"},
    {"time": "12:00", "title": "Detak Sumbar Siang", "desc": "Rangkuman berita terkini tengah hari dari seluruh wilayah Sumbar.", "category": "News"},
    {"time": "13:30", "title": "Feature Daerah", "desc": "Program dokumenter lokal yang mengangkat potensi Sumatera Barat.", "category": "Documentary"},
    {"time": "15:30", "title": "Salingka Minang Sore", "desc": "Menemani sore Anda dengan sajian hiburan dan seni pertunjukan.", "category": "Culture"},
    {"time": "17:00", "title": "Mimbar Agama", "desc": "Siaran keagamaan Islam dan kajian fikih sehari-hari.", "category": "Religion"},
    {"time": "19:00", "title": "Detak Sumbar Utama", "desc": "Program berita utama malam hari menyajikan laporan mendalam.", "category": "News"},
    {"time": "20:30", "title": "Talkshow Interaktif", "desc": "Diskusi publik bersama tokoh daerah mengulas isu-isu hangat.", "category": "Talk Show"},
    {"time": "22:00", "title": "Sinema / Salingka Minang Malam", "desc": "Tayangan hiburan malam drama dan komedi Minang.", "category": "Entertainment"},
    {"time": "23:59", "title": "Padang TV Night Broadcast", "desc": "Rangkaian siaran ulang program-program unggulan Padang TV.", "category": "Entertainment"},
]


def fetch_schedule_html() -> str:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
        "Referer": "https://padangtv.id/",
    }
    session = create_robust_session(headers=headers)
    try:
        print("[*] Fetching schedule page from Padang TV...")
        response = session.get(SCHEDULE_URL, timeout=15)
        if response.status_code == 200:
            return response.text
        print(f"[!] Failed to fetch schedule page, status code: {response.status_code}")
    except Exception as exc:
        print(f"[!] Error fetching schedule page: {exc}")
    return ""


def parse_schedule(html_content: str) -> list[dict]:
    programs: list[dict] = []
    seen_times: set[str] = set()

    if html_content:
        soup = BeautifulSoup(html_content, "html.parser")
        container = soup.select_one(".entry-content") or soup
        items = (
            container.select("tr")
            or container.select(".elementor-icon-list-item")
            or container.select(".schedule-item, .tv-schedule, article p, article div")
        )

        for item in items:
            text = clean_xml_text(item.get_text(separator=" ", strip=True))
            if not text:
                continue
            match = TIME_PATTERN.search(text)
            if not match:
                continue

            raw_time = match.group(1).replace(".", ":")
            parts = raw_time.split(":")
            time_str = f"{int(parts[0]):02d}:{parts[1]}"
            if int(parts[0]) > 23 or time_str in seen_times:
                continue

            title = clean_xml_text(text[match.end():].strip(" -–:|\t\n\r"))
            if len(title) < 2:
                continue

            seen_times.add(time_str)
            programs.append({
                "time": time_str,
                "title": title,
                "desc": "",
                "category": "General",
            })

    if programs:
        programs.sort(key=lambda x: x["time"])
        return programs

    print("[!] Webpage schedule empty or unparseable. Using fallback schedule...")
    return FALLBACK_PROGRAMS


def build_xmltv(base_programs: list[dict]) -> ET.ElementTree:
    tv = ET.Element("tv", {"generator-info-name": "PadangTV-EPG-Generator"})

    channel = ET.SubElement(tv, "channel", id=CHANNEL_ID)
    ET.SubElement(channel, "display-name").text = CHANNEL_NAME
    ET.SubElement(channel, "icon", src=LOGO_URL)

    tz_info = get_tz_from_offset(TZ_OFFSET)
    now_wib = get_now_in_channel_tz(TZ_OFFSET)
    dates_to_generate = [now_wib.date() + timedelta(days=i) for i in range(3)]

    for current_date in dates_to_generate:
        valid_items = []
        for prog in base_programs:
            try:
                t_val = datetime.strptime(prog["time"], "%H:%M").time()
                start_dt = datetime.combine(current_date, t_val, tzinfo=tz_info)
                valid_items.append((start_dt, prog))
            except Exception as exc:
                print(f"[!] Skipping invalid schedule entry {prog}: {exc}")

        slots = build_sequential_slots(
            valid_items,
            get_start_dt=lambda entry: entry[0],
            default_duration=timedelta(hours=3),
        )

        for start_dt, stop_dt, (_, prog) in slots:
            programme = ET.SubElement(
                tv,
                "programme",
                start=format_xmltv_date(start_dt, TZ_OFFSET),
                stop=format_xmltv_date(stop_dt, TZ_OFFSET),
                channel=CHANNEL_ID,
            )
            ET.SubElement(programme, "title", lang="id").text = clean_xml_text(prog["title"])
            ET.SubElement(programme, "desc", lang="id").text = clean_xml_text(prog.get("desc", ""))
            ET.SubElement(programme, "category", lang="en").text = clean_xml_text(prog.get("category", "General"))
            ET.SubElement(programme, "icon", src=LOGO_URL)

    try:
        ET.indent(tv, space="  ")
    except AttributeError:
        pass

    return ET.ElementTree(tv)


def write_xml_atomic(tree: ET.ElementTree, output_path: str) -> None:
    tmp_path = f"{output_path}.tmp"
    with open(tmp_path, "wb") as f:
        tree.write(f, encoding="utf-8", xml_declaration=True)
        f.flush()
    os.replace(tmp_path, output_path)


def main() -> None:
    html_data = fetch_schedule_html()
    programs = parse_schedule(html_data)
    tree = build_xmltv(programs)
    write_xml_atomic(tree, OUTPUT_EPG)
    print(f"[SUCCESS] Updated {OUTPUT_EPG} successfully.")


if __name__ == "__main__":
    main()

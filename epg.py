import base64
import html
import io
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import pandas as pd
import requests
import urllib3
from bs4 import BeautifulSoup

from utils import (
    clean_text_str,
    clean_url_str,
    clean_xml_text,
    create_robust_session,
    extract_icon_from_any,
    format_offset_str,
    get_tz_from_offset,
    load_json_cache,
    save_json_cache,
)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
}

HTTP_SESSION = create_robust_session(HEADERS)

TIME_PATTERN_HM = re.compile(r"(\b[0-2]?\d[:.][0-5]\d\b)")
TIME_PATTERN_AMPM = re.compile(r"(\d{1,2}:\d{2}\s*(?:AM|PM|am|pm))", re.IGNORECASE)

EPG_TARGET_SOURCES = [
    # 1. TP CHANNEL THAILAND
    {"id": "TPChannel.th", "name": "TP Channel", "url": "https://www.tpchannel.org/tv/schedule", "utc_offset": "+0700"},

    # 2. RED BULL TV CHANNELS
    {"id": "RedBullTV.global", "name": "Red Bull TV: World of Red Bull", "rrn": "rrn:content:video-channels:c81f8686-ab67-4965-ba04-5f6658bb96cc", "utc_offset": "+0700"},
    {"id": "RedBullPadel.global", "name": "Red Bull TV: Padel", "rrn": "rrn:content:video-channels:e0e6dee0-8c39-4de1-9488-72828468efe0", "utc_offset": "+0700"},
    {"id": "RedBullBike.global", "name": "Red Bull TV: Bike", "rrn": "rrn:content:video-channels:ee30c528-32b1-4604-8976-e3bcee4ae7f0", "utc_offset": "+0700"},
    {"id": "RedBullAdventure.global", "name": "Red Bull TV: Adventure", "rrn": "rrn:content:video-channels:870bcfa8-62b1-4e84-9c85-39f083df368a", "utc_offset": "+0700"},
    {"id": "RedBullMotorsports.global", "name": "Red Bull TV: Motorsports", "rrn": "rrn:content:video-channels:fd4ed3c9-1800-477b-9909-53255da06632", "utc_offset": "+0700"},
    {"id": "RedBullSurfing.global", "name": "Red Bull TV: Surfing", "rrn": "rrn:content:video-channels:2f6afaec-7ade-4fb8-961a-a51aa8279a99", "utc_offset": "+0700"},
    {"id": "RedBullSkateboarding.global", "name": "Red Bull TV: Skateboarding", "rrn": "rrn:content:video-channels:5021f46c-6f34-4f51-ba1f-967f2885ac97", "utc_offset": "+0700"},
    {"id": "RedBullWinter.global", "name": "Red Bull TV: Winter", "rrn": "rrn:content:video-channels:f4aa4fe4-5ce6-4b1c-a60b-abc6f21f16d0", "utc_offset": "+0700"},
    {"id": "RedBullActionReel.global", "name": "Red Bull TV: Action Reel", "rrn": "rrn:content:video-channels:69a66f02-21fd-42a1-be5b-6965541cfe6a", "utc_offset": "+0700"},

    # 3. CLTV36 PHILIPPINES
    {"id": "CLTV36.ph", "name": "CLTV36", "url": "https://cltv36.tv/tv-programs/", "utc_offset": "+0800"},

    # 4. QAZAQSTAN NETWORK
    {"id": "Qazaqstan.kz", "name": "Qazaqstan TV", "url": "https://qazaqstan.tv/program", "utc_offset": "+0500"},
    {"id": "QazaqstanInt.kz", "name": "Qazaqstan International", "url": "https://qazaqstan.tv/program", "utc_offset": "+0500"},
    {"id": "Balapan.kz", "name": "Balapan TV", "url": "https://balapan.tv/program", "utc_offset": "+0500"},
    {"id": "AbaiTV.kz", "name": "Abai TV", "url": "https://abaitv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "Qazsport.kz", "name": "Qazsport", "url": "https://qazsporttv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "AqjaiyqTV.kz", "name": "Aqjaiyq TV", "url": "https://aqjaiyqtv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "AqtobeTV.kz", "name": "Aqtobe TV", "url": "https://aqtobetv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "AltaiTV.kz", "name": "Altai TV", "url": "https://altaitv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "AtyrauTV.kz", "name": "Atyrau TV", "url": "https://atyrautv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "ErtisTV.kz", "name": "Ertis TV", "url": "https://ertistv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "JambylTV.kz", "name": "Jambyl TV", "url": "https://jambyltv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "KoksheTV.kz", "name": "Kokshe TV", "url": "https://kokshetv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "MangystauTV.kz", "name": "Mangystau TV", "url": "https://mangystautv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "OntustikTV.kz", "name": "Ontustik TV", "url": "https://ontustiktv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "QostanaiTV.kz", "name": "Qostanai TV", "url": "https://qostanaitv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "QyzyljarTV.kz", "name": "Qyzyljar TV", "url": "https://qyzyljartv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "QyzylordaTV.kz", "name": "Qyzylorda TV", "url": "https://qyzylordatv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "SaryarqaTV.kz", "name": "Saryarqa TV", "url": "https://saryarqatv.kz/kz/program", "utc_offset": "+0500"},
    {"id": "SemeiTV.kz", "name": "Semei TV", "url": "https://semeitv.kz/kz/program", "utc_offset": "+0500"},

    # 5. INDONESIANA TV
    {"id": "Indonesiana_MMF.id", "name": "Indonesiana TV MMF", "code": "MMF", "utc_offset": "+0700"},
    {"id": "Indonesiana_MKU.id", "name": "Indonesiana TV MKU", "code": "MKU", "utc_offset": "+0700"},

    # 6. KBS WORLD
    {"id": "KBSWorld.id", "name": "KBS World", "utc_offset": "+0700"},
]


def format_xmltv_date(dt_obj, utc_offset="+0700"):
    norm_offset = format_offset_str(utc_offset)
    return dt_obj.strftime(f"%Y%m%d%H%M%S {norm_offset}")


def get_now_in_channel_tz(offset_str):
    tz_info = get_tz_from_offset(offset_str)
    return datetime.now(timezone.utc).astimezone(tz_info)


def parse_iso_to_tz(iso_val, target_tz):
    if iso_val is None or iso_val == "":
        return None
    raw = str(iso_val).strip()
    if not raw:
        return None
    if raw.upper().endswith("Z"):
        raw = raw[:-1] + "+00:00"
    raw = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", raw)
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        dt = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(raw[:19], fmt)
                break
            except ValueError:
                continue
        if dt is None:
            return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=target_tz)
    return dt.astimezone(target_tz)


def decode_base64_json(data_b64):
    if not data_b64:
        return None
    try:
        raw = str(data_b64).strip()
        padding = "=" * (-len(raw) % 4)
        decoded_bytes = base64.b64decode(raw + padding)
        return json.loads(decoded_bytes.decode("utf-8"))
    except Exception:
        return None


def _extract_balanced_json_assignment(text, var_pattern, open_char, close_char):
    results = []
    decoder = json.JSONDecoder()
    for match in re.finditer(var_pattern, text):
        var_name = match.group(1) if match.lastindex else ""
        idx = match.end()
        while idx < len(text) and text[idx].isspace():
            idx += 1
        if idx >= len(text) or text[idx] != open_char:
            continue
        try:
            obj, _ = decoder.raw_decode(text[idx:])
            if open_char == "[" and isinstance(obj, list):
                results.append((var_name, obj))
            elif open_char == "{" and isinstance(obj, dict):
                results.append((var_name, obj))
        except json.JSONDecodeError:
            continue
    return results


# --- 1. TIVIE.ID MODULE ---
CF_WORKER_URL = "https://tivie-proxy.sulthan-pamenan.workers.dev"
TIVIE_CACHE_DIR = "Cache"
TIVIE_PROGRAM_CACHE_FILE = os.path.join(TIVIE_CACHE_DIR, "tivie_program_cache.json")
TIVIE_CHANNELS_CACHE_FILE = os.path.join(TIVIE_CACHE_DIR, "tivie_channels_cache.json")
TIVIE_DETAIL_TTL_SECONDS = 7 * 24 * 3600

TIVIE_PROGRAM_DETAIL_CACHE = {}
TIVIE_CHANNEL_ICON_CACHE = {}
TIVIE_CACHE_LOCK = threading.Lock()
TIVIE_DISK_LOADED = False

TIVIE_MASTER_FALLBACK = [
    {"id": "antv", "name": "ANTV"}, {"id": "btv", "name": "BTV"},
    {"id": "cnnindonesia", "name": "CNN Indonesia"}, {"id": "garudatv", "name": "Garuda TV"},
    {"id": "gtv", "name": "GTV"}, {"id": "indosiar", "name": "Indosiar"},
    {"id": "inews", "name": "iNews"}, {"id": "kompastv", "name": "Kompas TV"},
    {"id": "mdtv", "name": "MDTV"}, {"id": "mentaritv", "name": "Mentari TV"},
    {"id": "metrotv", "name": "Metro TV"}, {"id": "mnctv", "name": "MNC TV"},
    {"id": "moji", "name": "MOJI"}, {"id": "nusantaratv", "name": "Nusantara TV"},
    {"id": "rcti", "name": "RCTI"}, {"id": "rtv", "name": "RTV"},
    {"id": "sctv", "name": "SCTV"}, {"id": "sinpotv", "name": "Sin Po TV"},
    {"id": "transtv", "name": "Trans TV"}, {"id": "trans7", "name": "Trans 7"},
    {"id": "tvone", "name": "tvOne"}, {"id": "tvri", "name": "TVRI"},
    {"id": "vtv", "name": "VTV"}, {"id": "sindonews", "name": "Sindonews TV"},
    {"id": "axn", "name": "AXN"}, {"id": "beinsports1", "name": "beIN Sports 1"},
    {"id": "beinsports2", "name": "beIN Sports 2"}, {"id": "beinsports3", "name": "beIN Sports 3"},
    {"id": "ccm", "name": "CCM"}, {"id": "celestialmovies", "name": "Celestial Movies"},
    {"id": "cinemaworld", "name": "CinemaWorld"}, {"id": "cinemax", "name": "Cinemax"},
    {"id": "galaxy", "name": "Galaxy"}, {"id": "galaxypremium", "name": "Galaxy Premium"},
    {"id": "hbo", "name": "HBO"}, {"id": "hbofamily", "name": "HBO Family"},
    {"id": "hbohits", "name": "HBO Hits"}, {"id": "hbosignature", "name": "HBO Signature"},
    {"id": "hits", "name": "HITS"}, {"id": "hitsmovies", "name": "HITS Movies"},
    {"id": "hitsnow", "name": "HITS Now"}, {"id": "imc", "name": "IMC"},
    {"id": "kplus", "name": "K-Plus"}, {"id": "kix", "name": "KIX"},
    {"id": "lifetime", "name": "Lifetime"}, {"id": "rockaction", "name": "Rock Action"},
    {"id": "rockentertainment", "name": "Rock Entertainment"}, {"id": "spotv", "name": "SpoTV"},
    {"id": "spotv2", "name": "SpoTV2"}, {"id": "studiouniversal", "name": "Studio Universal"},
    {"id": "thrill", "name": "Thrill"}, {"id": "tvn", "name": "tvN"},
    {"id": "tvnmovies", "name": "tvN Movies"}, {"id": "warner", "name": "Warner TV"},
    {"id": "zeebioskop", "name": "Zee Bioskop"},
]


def _ensure_tivie_disk_cache_loaded():
    global TIVIE_DISK_LOADED
    with TIVIE_CACHE_LOCK:
        if TIVIE_DISK_LOADED:
            return
        disk_progs = load_json_cache(TIVIE_PROGRAM_CACHE_FILE, max_age_seconds=TIVIE_DETAIL_TTL_SECONDS)
        if isinstance(disk_progs, dict):
            for k, v in disk_progs.items():
                if isinstance(v, dict) and k not in TIVIE_PROGRAM_DETAIL_CACHE:
                    TIVIE_PROGRAM_DETAIL_CACHE[k] = {
                        "icon": clean_url_str(v.get("icon", "")),
                        "category": clean_xml_text(v.get("category", "")),
                        "subtitle": clean_xml_text(v.get("subtitle", "")),
                        "desc": clean_xml_text(v.get("desc", "")),
                    }

        disk_chs = load_json_cache(TIVIE_CHANNELS_CACHE_FILE, max_age_seconds=TIVIE_DETAIL_TTL_SECONDS)
        if isinstance(disk_chs, dict):
            for real_id, info in disk_chs.items():
                if isinstance(info, dict):
                    icon_url = clean_url_str(info.get("icon", ""))
                    if icon_url and real_id not in TIVIE_CHANNEL_ICON_CACHE:
                        TIVIE_CHANNEL_ICON_CACHE[real_id] = icon_url

        TIVIE_DISK_LOADED = True


def _persist_tivie_caches():
    with TIVIE_CACHE_LOCK:
        prog_snapshot = dict(TIVIE_PROGRAM_DETAIL_CACHE)
        ch_snapshot = {k: {"icon": v} for k, v in TIVIE_CHANNEL_ICON_CACHE.items() if v}
    if prog_snapshot:
        save_json_cache(TIVIE_PROGRAM_CACHE_FILE, prog_snapshot)
    if ch_snapshot:
        save_json_cache(TIVIE_CHANNELS_CACHE_FILE, ch_snapshot)


def discover_tivie_channels():
    _ensure_tivie_disk_cache_loaded()
    channels, added_ids = [], set()
    for m_ch in TIVIE_MASTER_FALLBACK:
        real_id = m_ch["id"]
        if real_id not in added_ids:
            added_ids.add(real_id)
            channels.append({
                "id": f"Tivie_{real_id}.id",
                "real_id": real_id,
                "name": m_ch["name"],
                "icon": TIVIE_CHANNEL_ICON_CACHE.get(real_id, ""),
            })
    return channels


def _normalize_tivie_program_url(href_val):
    if not href_val:
        return ""
    raw = str(href_val).strip()
    if raw.startswith(("http://", "https://")):
        return raw if "/program/" in raw else ""
    if raw.startswith("/program/"):
        return f"https://tivie.id{raw}"
    return ""


def _build_tivie_proxy_program_url(program_url):
    match = re.search(r"https?://[^/]+(/program/[^?#]+)", program_url)
    if match and CF_WORKER_URL:
        return f"{CF_WORKER_URL.rstrip('/')}{match.group(1)}"
    return program_url


def fetch_tivie_program_detail(program_url):
    _ensure_tivie_disk_cache_loaded()
    clean_prog_url = _normalize_tivie_program_url(program_url)
    if not clean_prog_url:
        return {"icon": "", "category": "", "subtitle": "", "desc": ""}

    cache_key = clean_prog_url.split("?")[0]
    with TIVIE_CACHE_LOCK:
        if cache_key in TIVIE_PROGRAM_DETAIL_CACHE:
            return TIVIE_PROGRAM_DETAIL_CACHE[cache_key]

    detail = {"icon": "", "category": "", "subtitle": "", "desc": ""}
    candidate_urls = []
    proxy_url = _build_tivie_proxy_program_url(clean_prog_url)
    if proxy_url:
        candidate_urls.append(proxy_url)
    if clean_prog_url not in candidate_urls:
        candidate_urls.append(clean_prog_url)

    for target_url in candidate_urls:
        try:
            res = HTTP_SESSION.get(
                target_url,
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "id,en-US;q=0.9,en;q=0.8",
                    "Referer": "https://tivie.id/",
                },
                timeout=12,
            )
            if res.status_code != 200 or not res.text:
                continue

            soup = BeautifulSoup(res.text, "html.parser")
            main_el = soup.find("main", id="main-content") or soup.find("main") or soup

            poster_el = main_el.select_one("div.aspect-video img[src], img[src*='/tivie/poster/']")
            if poster_el:
                detail["icon"] = extract_icon_from_any(poster_el.get("src") or "")
            if not detail["icon"]:
                og_img = soup.find("meta", property="og:image")
                if og_img and og_img.get("content"):
                    detail["icon"] = extract_icon_from_any(og_img.get("content"))

            cats = []
            for cat_link in main_el.select("a[href*='/programs/']"):
                c_txt = clean_xml_text(cat_link.get_text(" ", strip=True))
                if c_txt and len(c_txt) <= 40 and c_txt.lower() not in {"semua", "all", "program", "programs"}:
                    if c_txt not in cats:
                        cats.append(c_txt)
            if cats:
                detail["category"] = " / ".join(cats[:2])

            h1_el = main_el.find("h1")
            if h1_el:
                h1_txt = clean_xml_text(h1_el.get_text(" ", strip=True))
                ep_match = re.search(r"\b(?:eps?\.?|episode|season\s*\d+|part\s*\d+)\s*[:#-]?\s*\d+\b", h1_txt, re.I)
                if ep_match:
                    detail["subtitle"] = ep_match.group(0).strip()

            h2_el = main_el.find("h2")
            if h2_el:
                if h2_el.parent:
                    for hidden_el in h2_el.parent.select(".hide"):
                        hidden_el.decompose()
                p_el = h2_el.find_next("p")
                if p_el:
                    for hidden_el in p_el.select(".hide"):
                        hidden_el.decompose()
                    p_text = clean_xml_text(p_el.get_text(" ", strip=True))
                    if p_text and not p_text.lower().startswith("jadwal siaran tayangan"):
                        detail["desc"] = p_text

            if not detail["desc"]:
                meta_desc = soup.find("meta", attrs={"name": "description"}) or soup.find("meta", property="og:description")
                if meta_desc and meta_desc.get("content"):
                    m_txt = clean_xml_text(meta_desc.get("content"))
                    if m_txt and not m_txt.lower().startswith("jadwal siaran tayangan"):
                        detail["desc"] = m_txt

            if detail["icon"] or detail["category"] or detail["desc"] or detail["subtitle"]:
                break
        except Exception:
            continue

    with TIVIE_CACHE_LOCK:
        TIVIE_PROGRAM_DETAIL_CACHE[cache_key] = detail

    return detail


def resolve_tivie_details_batch(prog_urls, max_workers=10):
    _ensure_tivie_disk_cache_loaded()
    pending_urls = []
    seen_keys = set()

    for u in prog_urls:
        norm = _normalize_tivie_program_url(u)
        if not norm:
            continue
        key = norm.split("?")[0]
        if key in seen_keys:
            continue
        seen_keys.add(key)
        with TIVIE_CACHE_LOCK:
            already_cached = key in TIVIE_PROGRAM_DETAIL_CACHE
        if not already_cached:
            pending_urls.append(norm)

    if not pending_urls:
        return

    with ThreadPoolExecutor(max_workers=min(max_workers, len(pending_urls))) as executor:
        list(executor.map(fetch_tivie_program_detail, pending_urls))


def scrape_single_tivie_channel(ch):
    _ensure_tivie_disk_cache_loaded()
    ch_id, real_id, ch_name = ch["id"], ch["real_id"], ch["name"]
    ch_icon = clean_url_str(ch.get("icon", "")) or TIVIE_CHANNEL_ICON_CACHE.get(real_id, "")
    wib_tz = get_tz_from_offset("+0700")
    url = f"{CF_WORKER_URL}/channel/{real_id}"
    draft_programmes = []
    urls_to_resolve = []
    programmes = []

    try:
        res = HTTP_SESSION.get(
            url,
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "id,en-US;q=0.9,en;q=0.8",
            },
            timeout=15,
        )
        if res.status_code == 200 and res.text:
            soup = BeautifulSoup(res.text, "html.parser")
            logo_img = soup.select_one(
                "img[src*='/tivie/channel/'], img[alt*='logo' i], img.channel-logo, .channel-header img"
            )
            if logo_img and logo_img.get("src"):
                parsed_logo = extract_icon_from_any(logo_img.get("src"))
                if parsed_logo:
                    ch_icon = parsed_logo
                    with TIVIE_CACHE_LOCK:
                        TIVIE_CHANNEL_ICON_CACHE[real_id] = ch_icon

            title_to_prog_url = {}
            for a_tag in soup.select("a[href*='/program/']"):
                p_url = _normalize_tivie_program_url(a_tag.get("href"))
                if not p_url:
                    continue
                a_text = clean_xml_text(a_tag.get_text(" ", strip=True)).lower()
                if a_text and a_text not in title_to_prog_url:
                    title_to_prog_url[a_text] = p_url

            json_ld_scripts = soup.find_all("script", type="application/ld+json")
            for script in json_ld_scripts:
                if not script.string:
                    continue
                try:
                    data = json.loads(script.string)
                    items = data if isinstance(data, list) else [data]

                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        if item.get("@type") == "BroadcastEvent":
                            start_iso = item.get("startDate")
                            end_iso = item.get("endDate")
                            name = clean_xml_text(item.get("name", ""))
                            desc = clean_xml_text(item.get("description", ""))
                            category = clean_xml_text(item.get("genre") or "")
                            prog_icon = extract_icon_from_any(
                                item.get("image") or item.get("thumbnailUrl") or ""
                            )

                            if not start_iso or not end_iso or not name:
                                continue

                            start_dt = parse_iso_to_tz(start_iso, wib_tz)
                            stop_dt = parse_iso_to_tz(end_iso, wib_tz)
                            if not start_dt or not stop_dt:
                                continue
                            if stop_dt <= start_dt:
                                stop_dt += timedelta(days=1)

                            prog_url = _normalize_tivie_program_url(item.get("url") or "")
                            if not prog_url:
                                prog_url = title_to_prog_url.get(name.lower(), "")

                            if prog_url and (not prog_icon or not category or not desc):
                                urls_to_resolve.append(prog_url)

                            draft_programmes.append({
                                "channel": ch_id,
                                "start_dt": start_dt,
                                "start": format_xmltv_date(start_dt, "+0700"),
                                "stop": format_xmltv_date(stop_dt, "+0700"),
                                "title": name,
                                "subtitle": "",
                                "desc": desc,
                                "category": category,
                                "icon": prog_icon,
                                "prog_url": prog_url,
                                "lang": "id",
                            })
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue

        if urls_to_resolve:
            resolve_tivie_details_batch(urls_to_resolve, max_workers=8)

        draft_programmes.sort(key=lambda x: x["start_dt"].astimezone(timezone.utc))

        for p in draft_programmes:
            p.pop("start_dt", None)
            prog_url = p.pop("prog_url", "")
            if prog_url:
                extra = fetch_tivie_program_detail(prog_url)
                if not p["icon"] and extra.get("icon"):
                    p["icon"] = extra["icon"]
                if not p["category"] and extra.get("category"):
                    p["category"] = extra["category"]
                if not p["subtitle"] and extra.get("subtitle"):
                    p["subtitle"] = extra["subtitle"]
                if not p["desc"] and extra.get("desc"):
                    p["desc"] = extra["desc"]
            programmes.append(p)

        if programmes:
            print(f"[✓] Tivie.id [{ch_name}]: Successfully loaded {len(programmes)} programs!")

    except Exception as e:
        print(f"[!] Tivie Error [{ch_name}]: {e}")

    return {"id": ch_id, "name": ch_name, "icon": ch_icon}, programmes


def fetch_all_tivie_parallel():
    channels = discover_tivie_channels()
    print(f"[*] Starting parallel EPG extraction for {len(channels)} Tivie.id channels...")
    all_channels, all_programmes = [], []

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = executor.map(scrape_single_tivie_channel, channels)
        for ch_info, progs in results:
            if progs:
                all_channels.append(ch_info)
                all_programmes.extend(progs)

    _persist_tivie_caches()
    print(f"[✓] Tivie.id: Successfully extracted {len(all_channels)} active channels & {len(all_programmes)} programs!")
    return all_channels, all_programmes


# --- 2. DENS.TV MODULE ---
DENS_CACHE_DIR = "Cache"
DENS_CHANNELS_CACHE_FILE = os.path.join(DENS_CACHE_DIR, "dens_channels_cache.json")
DENS_CACHE_TTL_SECONDS = 7 * 24 * 3600

DENS_CHANNEL_ICON_CACHE = {}
DENS_CACHE_LOCK = threading.Lock()
DENS_DISK_LOADED = False

DENS_PLACEHOLDER_TITLES = {
    "the schedule is not available",
    "schedule not available",
    "no schedule available",
}

DENS_FALLBACK_CATEGORIES = ["tv-local", "tv-premium", "tv-international", "tv-free-streaming"]


def _ensure_dens_disk_cache_loaded():
    global DENS_DISK_LOADED
    with DENS_CACHE_LOCK:
        if DENS_DISK_LOADED:
            return
        disk_chs = load_json_cache(DENS_CHANNELS_CACHE_FILE, max_age_seconds=DENS_CACHE_TTL_SECONDS)
        if isinstance(disk_chs, dict):
            for ch_key, info in disk_chs.items():
                if isinstance(info, dict):
                    icon_url = clean_url_str(info.get("icon", ""))
                    if icon_url and ch_key not in DENS_CHANNEL_ICON_CACHE:
                        DENS_CHANNEL_ICON_CACHE[ch_key] = icon_url
        DENS_DISK_LOADED = True


def _persist_dens_caches():
    with DENS_CACHE_LOCK:
        ch_snapshot = {k: {"icon": v} for k, v in DENS_CHANNEL_ICON_CACHE.items() if v}
    if ch_snapshot:
        save_json_cache(DENS_CHANNELS_CACHE_FILE, ch_snapshot)


def get_official_dens_channels():
    return [
        {"id_num": "3", "slug": "live-streaming-1", "id": "Dens_live-streaming-1.id", "name": "Live Streaming 1", "cat": "tv-local"},
        {"id_num": "107", "slug": "densplay", "id": "Dens_densplay.id", "name": "DensPlay", "cat": "tv-local"},
        {"id_num": "42", "slug": "denslifestyle", "id": "Dens_denslifestyle.id", "name": "Dens Lifestyle", "cat": "tv-local"},
        {"id_num": "117", "slug": "densfood-channel", "id": "Dens_densfood-channel.id", "name": "Dens Food Channel", "cat": "tv-local"},
        {"id_num": "102", "slug": "densshowbiz", "id": "Dens_densshowbiz.id", "name": "Dens ShowBiz", "cat": "tv-local"},
        {"id_num": "1", "slug": "densknowledge", "id": "Dens_densknowledge.id", "name": "Dens Knowledge", "cat": "tv-local"},
        {"id_num": "137", "slug": "channel-jowo", "id": "Dens_channel-jowo.id", "name": "Channel Jowo", "cat": "tv-local"},
        {"id_num": "131", "slug": "berita-satu", "id": "Dens_berita-satu.id", "name": "BeritaSatu World", "cat": "tv-local"},
        {"id_num": "94", "slug": "elshinta-tv", "id": "Dens_elshinta-tv.id", "name": "Elshinta TV", "cat": "tv-local"},
        {"id_num": "122", "slug": "magna-channel", "id": "Dens_magna-channel.id", "name": "Magna Channel", "cat": "tv-local"},
        {"id_num": "118", "slug": "tvri-sport", "id": "Dens_tvri-sport.id", "name": "TVRI Sport", "cat": "tv-local"},
        {"id_num": "112", "slug": "jak-tv", "id": "Dens_jak-tv.id", "name": "Jak TV", "cat": "tv-local"},
        {"id_num": "21", "slug": "rodjatv", "id": "Dens_rodjatv.id", "name": "Rodja TV", "cat": "tv-local"},
        {"id_num": "23", "slug": "daai-tv", "id": "Dens_daai-tv.id", "name": "DAAI TV", "cat": "tv-local"},
        {"id_num": "92", "slug": "my-cinema-europe-hd", "id": "Dens_my-cinema-europe-hd.id", "name": "My Cinema Europe", "cat": "tv-premium"},
        {"id_num": "127", "slug": "crema-tv", "id": "Dens_crema-tv.id", "name": "Crema TV", "cat": "tv-premium"},
        {"id_num": "143", "slug": "qwest-tv", "id": "Dens_qwest-tv.id", "name": "Qwest TV", "cat": "tv-premium"},
        {"id_num": "128", "slug": "stingray-classica", "id": "Dens_stingray-classica.id", "name": "Stingray Classica", "cat": "tv-premium"},
        {"id_num": "130", "slug": "dance-tv", "id": "Dens_dance-tv.id", "name": "Dance TV", "cat": "tv-premium"},
        {"id_num": "98", "slug": "motorvision", "id": "Dens_motorvision.id", "name": "Motorvision+", "cat": "tv-premium"},
        {"id_num": "61", "slug": "cna", "id": "Dens_cna.id", "name": "CNA", "cat": "tv-international"},
        {"id_num": "77", "slug": "nhk-world-japan", "id": "Dens_nhk-world-japan.id", "name": "NHK World Japan", "cat": "tv-international"},
        {"id_num": "56", "slug": "al-jazeera-english", "id": "Dens_al-jazeera-english.id", "name": "Al Jazeera English", "cat": "tv-international"},
        {"id_num": "41", "slug": "trt-world", "id": "Dens_trt-world.id", "name": "TRT World", "cat": "tv-international"},
        {"id_num": "144", "slug": "russia-today-rt", "id": "Dens_russia-today-rt.id", "name": "RT News", "cat": "tv-international"},
        {"id_num": "79", "slug": "wion", "id": "Dens_wion.id", "name": "WION", "cat": "tv-international"},
        {"id_num": "104", "slug": "freedom", "id": "Dens_freedom.id", "name": "FreeDOM", "cat": "tv-international"},
        {"id_num": "27", "slug": "al-jazeera-arabic", "id": "Dens_al-jazeera-arabic.id", "name": "Al Jazeera Arabic", "cat": "tv-international"},
        {"id_num": "85", "slug": "cctv-4", "id": "Dens_cctv-4.id", "name": "CCTV-4", "cat": "tv-international"},
        {"id_num": "69", "slug": "france-24", "id": "Dens_france-24.id", "name": "France 24", "cat": "tv-international"},
        {"id_num": "146", "slug": "france-24-english", "id": "Dens_france-24-english.id", "name": "France 24 English", "cat": "tv-international"},
        {"id_num": "90", "slug": "tv5monde-asie", "id": "Dens_tv5monde-asie.id", "name": "TV5Monde Asie", "cat": "tv-international"},
        {"id_num": "81", "slug": "dw-tv", "id": "Dens_dw-tv.id", "name": "DW TV", "cat": "tv-international"},
        {"id_num": "132", "slug": "dim-tv", "id": "Dens_dim-tv.id", "name": "DIM TV", "cat": "tv-international"},
        {"id_num": "16", "slug": "cgtn-documentary", "id": "Dens_cgtn-documentary.id", "name": "CGTN Documentary", "cat": "tv-international"},
        {"id_num": "78", "slug": "tbn", "id": "Dens_tbn.id", "name": "TBN", "cat": "tv-international"},
        {"id_num": "88", "slug": "sunna-tv", "id": "Dens_sunna-tv.id", "name": "Saudi Sunnah TV", "cat": "tv-international"},
        {"id_num": "139", "slug": "wedotvmovies", "id": "Dens_wedotvmovies.id", "name": "wedo Movies", "cat": "tv-free-streaming"},
        {"id_num": "142", "slug": "wedotvamor", "id": "Dens_wedotvamor.id", "name": "wedo Amor", "cat": "tv-free-streaming"},
        {"id_num": "140", "slug": "wedotvbig-stories", "id": "Dens_wedotvbig-stories.id", "name": "wedo Big Stories", "cat": "tv-free-streaming"},
        {"id_num": "141", "slug": "wedosports", "id": "Dens_wedosports.id", "name": "wedoSports", "cat": "tv-free-streaming"},
    ]


def _parse_dens_dt(dt_val, tz):
    return parse_iso_to_tz(dt_val, tz)


def _extract_dens_epg_items(soup, id_num):
    epg_list = []
    for script in soup.find_all("script"):
        script_txt = script.string or script.text or ""
        if "tvEpg" not in script_txt:
            continue
        for _, parsed_data in _extract_balanced_json_assignment(
            script_txt, r"\b(tvEpg\w*)\s*=\s*", "[", "]"
        ):
            epg_list.extend(parsed_data)

    if not epg_list:
        for el in soup.select(".item-schedule[data-x-content]"):
            decoded = decode_base64_json(el.get("data-x-content", ""))
            if isinstance(decoded, dict):
                epg_list.append(decoded)
            elif isinstance(decoded, list):
                epg_list.extend(x for x in decoded if isinstance(x, dict))

    ch_icon = ""
    ch_var = f"tvChannel_{id_num}"
    for script in soup.find_all("script"):
        script_txt = script.string or script.text or ""
        if ch_var not in script_txt:
            continue
        for _, ch_obj in _extract_balanced_json_assignment(
            script_txt, rf"\b({re.escape(ch_var)})\s*=\s*", "{", "}"
        ):
            default_img = ch_obj.get("meta", {}).get("images", {}).get("default", "")
            ch_icon = extract_icon_from_any(default_img)
            if ch_icon:
                break
        if ch_icon:
            break

    if not ch_icon:
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content"):
            ch_icon = extract_icon_from_any(og_img.get("content"))

    return epg_list, ch_icon


def fetch_single_dens_channel(channel_info):
    _ensure_dens_disk_cache_loaded()
    wib_tz = get_tz_from_offset("+0700")
    ch_key = f"{channel_info['id_num']}_{channel_info['slug']}"
    ch_icon = clean_url_str(channel_info.get("icon", "")) or DENS_CHANNEL_ICON_CACHE.get(ch_key, "")

    primary_cat = channel_info.get("cat", "tv-local")
    candidate_cats = [primary_cat] + [c for c in DENS_FALLBACK_CATEGORIES if c != primary_cat]
    programmes = []

    try:
        soup = None
        active_cat = primary_cat
        for cat in candidate_cats:
            url = f"https://www.dens.tv/{cat}/watch/{channel_info['id_num']}/{channel_info['slug']}"
            res = HTTP_SESSION.get(
                url,
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "id,en-US;q=0.9,en;q=0.8",
                    "Referer": f"https://www.dens.tv/{cat}",
                },
                timeout=15,
            )
            if res.status_code == 200 and res.text and ("tvEpg" in res.text or "item-schedule" in res.text):
                soup = BeautifulSoup(res.text, "html.parser")
                active_cat = cat
                break

        if soup is not None:
            epg_list, extracted_icon = _extract_dens_epg_items(soup, channel_info["id_num"])

            if extracted_icon:
                ch_icon = extracted_icon
                with DENS_CACHE_LOCK:
                    DENS_CHANNEL_ICON_CACHE[ch_key] = ch_icon

            raw_progs = []
            for item in epg_list:
                if not isinstance(item, dict):
                    continue
                title = clean_xml_text(item.get("title", ""))
                if not title or title.lower() in DENS_PLACEHOLDER_TITLES:
                    continue

                desc = clean_xml_text(item.get("description") or "")
                start_dt = _parse_dens_dt(item.get("start_time"), wib_tz)
                end_dt = _parse_dens_dt(item.get("end_time"), wib_tz)

                if start_dt:
                    if end_dt and end_dt <= start_dt:
                        end_dt += timedelta(days=1)
                    raw_progs.append({
                        "start_dt": start_dt,
                        "end_dt": end_dt,
                        "title": title,
                        "desc": desc,
                    })

            if raw_progs:
                raw_progs.sort(key=lambda x: x["start_dt"].astimezone(timezone.utc))
                seen_keys = set()

                for i, curr in enumerate(raw_progs):
                    start_dt = curr["start_dt"]
                    stop_dt = curr["end_dt"]

                    if not stop_dt:
                        if i + 1 < len(raw_progs):
                            stop_dt = raw_progs[i + 1]["start_dt"]
                            if stop_dt <= start_dt:
                                stop_dt += timedelta(days=1)
                        else:
                            stop_dt = start_dt + timedelta(hours=1)

                    start_fmt = format_xmltv_date(start_dt, "+0700")
                    stop_fmt = format_xmltv_date(stop_dt, "+0700")
                    dedup_key = (start_fmt, curr["title"].lower())

                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)

                    programmes.append({
                        "channel": channel_info["id"],
                        "start": start_fmt,
                        "stop": stop_fmt,
                        "title": curr["title"],
                        "desc": curr["desc"],
                        "lang": "id",
                    })

                if programmes:
                    cat_note = f" [{active_cat}]" if active_cat != primary_cat else ""
                    print(f"[✓] Dens.TV [{channel_info['name']}]{cat_note}: Successfully loaded {len(programmes)} programs!")

    except Exception as e:
        print(f"[!] Dens.TV Error [{channel_info['name']}]: {e}")

    return {
        "id": channel_info["id"],
        "name": channel_info["name"],
        "icon": ch_icon,
    }, programmes


def fetch_all_dens_parallel():
    _ensure_dens_disk_cache_loaded()
    channels_list = get_official_dens_channels()
    print(f"[*] Starting parallel EPG extraction for {len(channels_list)} Dens.TV channels...")
    all_channels, all_programmes = [], []

    with ThreadPoolExecutor(max_workers=9) as executor:
        results = executor.map(fetch_single_dens_channel, channels_list)
        for ch_info, progs in results:
            if progs:
                all_channels.append(ch_info)
                all_programmes.extend(progs)

    _persist_dens_caches()
    print(f"[✓] Dens.TV: Successfully extracted {len(all_channels)} active channels & {len(all_programmes)} programs!")
    return all_channels, all_programmes


# --- 3. INDONESIANA TV MODULE ---
INDONESIANA_CACHE_FILE = os.path.join("Cache", "indonesiana_cache.json")
INDONESIANA_CATEGORY_CACHE_FILE = os.path.join("Cache", "indonesiana_categories.json")
INDONESIANA_TOKEN_TTL_SECONDS = 12 * 3600
INDONESIANA_CATEGORY_TTL_SECONDS = 7 * 24 * 3600

INDONESIANA_CATEGORY_MAP = {}
INDONESIANA_CHANNEL_ICONS = {}
INDONESIANA_STATE_LOCK = threading.Lock()


def _indonesiana_headers(auth_token=None, referer="https://indonesiana.tv/live"):
    hdrs = {
        "accept": "application/json, text/plain, */*",
        "accept-language": "id,en-US;q=0.9,en;q=0.8",
        "origin": "https://indonesiana.tv",
        "referer": referer,
        "user-agent": HEADERS["User-Agent"],
    }
    if auth_token:
        hdrs["authorization"] = f"Bearer {auth_token}"
    return hdrs


def _extract_indonesiana_media(media_obj):
    if not media_obj:
        return ""
    if isinstance(media_obj, dict):
        derived = media_obj.get("derived")
        if isinstance(derived, dict):
            host = clean_url_str(derived.get("serverHost") or "")
            path = str(derived.get("path") or "").lstrip("/")
            if host and path:
                return clean_url_str(f"{host.rstrip('/')}/{path}")
    return extract_icon_from_any(media_obj)


def _load_indonesiana_categories(auth_token):
    with INDONESIANA_STATE_LOCK:
        if INDONESIANA_CATEGORY_MAP:
            return dict(INDONESIANA_CATEGORY_MAP)

    cached = load_json_cache(INDONESIANA_CATEGORY_CACHE_FILE, max_age_seconds=INDONESIANA_CATEGORY_TTL_SECONDS)
    if isinstance(cached, dict) and cached:
        with INDONESIANA_STATE_LOCK:
            INDONESIANA_CATEGORY_MAP.update(cached)
        return dict(cached)

    cat_map = {}
    try:
        res = HTTP_SESSION.get(
            "https://api.indonesianatv.app/v1/users/categories",
            params={"skip": 0, "limit": 50},
            headers=_indonesiana_headers(auth_token, referer="https://indonesiana.tv/"),
            timeout=12,
        )
        if res.status_code == 200:
            payload = res.json()
            items = payload.get("data", {}).get("items", []) if isinstance(payload, dict) else []
            for item in items:
                if isinstance(item, dict):
                    xid = str(item.get("xid") or "").strip()
                    name = clean_xml_text(item.get("name") or "")
                    if xid and name:
                        cat_map[xid] = name
    except Exception:
        pass

    if cat_map:
        save_json_cache(INDONESIANA_CATEGORY_CACHE_FILE, cat_map)
        with INDONESIANA_STATE_LOCK:
            INDONESIANA_CATEGORY_MAP.update(cat_map)

    return cat_map


def _discover_indonesiana_live_streams(auth_token):
    with INDONESIANA_STATE_LOCK:
        if INDONESIANA_CHANNEL_ICONS:
            return dict(INDONESIANA_CHANNEL_ICONS)

    icon_map = {}
    try:
        res = HTTP_SESSION.get(
            "https://api.indonesianatv.app/v1/users/live-streams",
            params={"skip": 0, "limit": 20},
            headers=_indonesiana_headers(auth_token, referer="https://indonesiana.tv/"),
            timeout=12,
        )
        if res.status_code == 200:
            payload = res.json()
            items = payload.get("data", {}).get("items", []) if isinstance(payload, dict) else []
            for item in items:
                if isinstance(item, dict):
                    xid = str(item.get("xid") or item.get("code") or "").strip().upper()
                    icon_url = _extract_indonesiana_media(item.get("icon")) or _extract_indonesiana_media(item.get("cover"))
                    if xid and icon_url:
                        icon_map[xid] = icon_url
    except Exception:
        pass

    if icon_map:
        with INDONESIANA_STATE_LOCK:
            INDONESIANA_CHANNEL_ICONS.update(icon_map)

    return icon_map


def _parse_indonesiana_timestamp(val, tz):
    if val is None or val == "":
        return None
    try:
        raw_str = str(val).strip()
        if raw_str.isdigit():
            ts = int(raw_str)
            if ts > 10**11:
                ts = ts // 1000
            return datetime.fromtimestamp(ts, tz)
        return parse_iso_to_tz(raw_str, tz)
    except Exception:
        return None


def get_or_refresh_indonesiana_token(channel_code):
    auth_token = None
    github_token = os.environ.get("GITHUB_TOKEN")
    gist_id = os.environ.get("GIST_ID")
    gist_filename = "indonesiana_token.json"

    if github_token and gist_id and channel_code:
        try:
            gist_url = f"https://api.github.com/gists/{gist_id}"
            gist_headers = {"Authorization": f"Bearer {github_token}", "Accept": "application/vnd.github+json"}
            gist_res = requests.get(gist_url, headers=gist_headers, timeout=10)
            if gist_res.status_code == 200:
                files = gist_res.json().get("files", {})
                if gist_filename in files:
                    content = json.loads(files[gist_filename]["content"])
                    saved_token = content.get("token")
                    if saved_token:
                        test_res = HTTP_SESSION.get(
                            f"https://api.indonesianatv.app/v1/users/live-streams/{channel_code}/programs",
                            params={"limit": 1},
                            headers=_indonesiana_headers(saved_token, referer="https://indonesiana.tv/"),
                            timeout=8,
                        )
                        if test_res.status_code == 200 and test_res.json().get("success"):
                            return saved_token
        except Exception:
            pass

    cache_data = load_json_cache(INDONESIANA_CACHE_FILE, max_age_seconds=INDONESIANA_TOKEN_TTL_SECONDS)
    if isinstance(cache_data, dict):
        auth_token = cache_data.get("token")

    if not auth_token:
        for attempt in range(3):
            try:
                session = create_robust_session(_indonesiana_headers(referer="https://indonesiana.tv/"))

                anon_url = "https://api.indonesianatv.app/v1/users/anon/sessions"
                anon_headers = {
                    "authorization": "Basic RjI5Q1c2NzY6dEZGNzJmNVNLN2lYbFFPTWNVYmFEVHpS",
                    "content-type": "application/json",
                }
                anon_res = session.post(anon_url, headers=anon_headers, json={}, timeout=25)

                if anon_res.status_code == 200:
                    anon_token = anon_res.json().get("data", {}).get("session", {}).get("token")
                    if anon_token:
                        email_url = "https://api.indonesianatv.app/v1/users/sessions/email"
                        email_headers = {
                            "authorization": f"Bearer {anon_token}",
                            "content-type": "application/json",
                        }
                        email_payload = {
                            "notification": {"channel": 0, "token": ""},
                            "email": os.environ.get("EMAIL"),
                            "password": os.environ.get("PASSWORD"),
                        }
                        email_res = session.post(email_url, headers=email_headers, json=email_payload, timeout=25)
                        if email_res.status_code == 200 and email_res.json().get("success"):
                            auth_token = email_res.json().get("data", {}).get("accessSession", {}).get("token")
                            break
            except Exception as e:
                print(f"[!] API Auth Exception (Attempt {attempt + 1}/3): {e}")

            time.sleep(2)

        if auth_token:
            token_payload = {"token": auth_token, "timestamp": datetime.now(timezone.utc).isoformat()}
            save_json_cache(INDONESIANA_CACHE_FILE, token_payload)
            if github_token and gist_id:
                try:
                    requests.patch(
                        f"https://api.github.com/gists/{gist_id}",
                        headers={"Authorization": f"Bearer {github_token}"},
                        json={"files": {gist_filename: {"content": json.dumps(token_payload, indent=2)}}},
                        timeout=10,
                    )
                except Exception:
                    pass

    return auth_token


def fetch_epg_indonesiana_with_token(target, auth_token):
    epg_id = target["id"]
    channel_code = str(target.get("code") or "").strip().upper()
    offset = format_offset_str(target.get("utc_offset", "+0700"))
    tz_info = get_tz_from_offset(offset)

    live_icons = _discover_indonesiana_live_streams(auth_token)
    cat_map = _load_indonesiana_categories(auth_token)

    ch_entry = {"id": epg_id, "name": target["name"]}
    if live_icons.get(channel_code):
        ch_entry["icon"] = live_icons[channel_code]

    channels = [ch_entry]
    programmes = []

    now_local = get_now_in_channel_tz(offset)
    start_timestamp = int(now_local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    end_timestamp = int((now_local + timedelta(days=2)).replace(hour=23, minute=59, second=59, microsecond=0).timestamp())

    api_url = f"https://api.indonesianatv.app/v1/users/live-streams/{channel_code}/programs"
    params = {"filters[startDate]": start_timestamp, "filters[endDate]": end_timestamp, "skip": 0, "limit": 2000}

    try:
        prog_res = HTTP_SESSION.get(
            api_url,
            params=params,
            headers=_indonesiana_headers(auth_token, referer="https://indonesiana.tv/live"),
            timeout=15,
        )
        if prog_res.status_code == 200:
            prog_data = prog_res.json()
            if prog_data.get("success"):
                items = prog_data.get("data", {}).get("items", [])

                if not items:
                    print(f"[!] Indonesiana TV [{target['name']}]: No schedule items found for this date range.")
                    return channels, programmes

                parsed_items = []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    title = clean_xml_text(item.get("name") or item.get("title") or "")
                    start_dt = _parse_indonesiana_timestamp(item.get("startDate") or item.get("start_time"), tz_info)
                    stop_dt = _parse_indonesiana_timestamp(item.get("endDate") or item.get("end_time"), tz_info)

                    if not title or not start_dt:
                        continue
                    if not stop_dt or stop_dt <= start_dt:
                        stop_dt = start_dt + timedelta(hours=1)

                    desc = clean_xml_text(item.get("description") or item.get("synopsis") or "")

                    cat_raw = item.get("category")
                    category_name = ""
                    if isinstance(cat_raw, dict):
                        category_name = clean_xml_text(cat_raw.get("name") or "")
                    elif isinstance(cat_raw, str):
                        category_name = cat_map.get(cat_raw.strip(), clean_xml_text(cat_raw))
                    if not category_name:
                        for xid_key in ("categoryXid", "categoryId", "xid"):
                            if item.get(xid_key) and str(item.get(xid_key)) in cat_map:
                                category_name = cat_map[str(item.get(xid_key))]
                                break

                    prog_icon = (
                        _extract_indonesiana_media(item.get("cover"))
                        or _extract_indonesiana_media(item.get("icon"))
                        or _extract_indonesiana_media(item.get("thumbnail"))
                        or ch_entry.get("icon", "")
                    )

                    prog_obj = {
                        "channel": epg_id,
                        "start": format_xmltv_date(start_dt, offset),
                        "stop": format_xmltv_date(stop_dt, offset),
                        "title": title,
                        "desc": desc,
                        "lang": "id",
                    }
                    if category_name:
                        prog_obj["category"] = category_name
                    if prog_icon:
                        prog_obj["icon"] = prog_icon

                    parsed_items.append((start_dt.astimezone(timezone.utc), stop_dt.astimezone(timezone.utc), prog_obj))

                parsed_items.sort(key=lambda x: (x[0], x[1]))
                programmes = [p for _, _, p in parsed_items]

                print(f"[✓] Indonesiana TV [{target['name']}]: Successfully loaded {len(programmes)} programs.")
    except Exception as e:
        print(f"[!] Indonesiana TV API Error [{target['name']}]: {e}")

    return channels, programmes


def fetch_epg_indonesiana(target):
    shared_auth_token = get_or_refresh_indonesiana_token(target.get("code"))
    if shared_auth_token:
        return fetch_epg_indonesiana_with_token(target, shared_auth_token)
    print(f"[!] Indonesiana TV [{target['name']}]: Failed to obtain token.")
    return [], []


def fetch_all_indonesiana(targets):
    if not targets:
        return [], []

    shared_auth_token = None
    for target in targets:
        shared_auth_token = get_or_refresh_indonesiana_token(target.get("code"))
        if shared_auth_token:
            break

    if not shared_auth_token:
        print("[!] Indonesiana TV: Failed to obtain shared token for all channels.")
        return [], []

    all_channels, all_programmes = [], []
    with ThreadPoolExecutor(max_workers=min(4, len(targets))) as executor:
        futures = [executor.submit(fetch_epg_indonesiana_with_token, t, shared_auth_token) for t in targets]
        for fut in futures:
            ch_list, progs = fut.result()
            if ch_list:
                all_channels.extend(ch_list)
                all_programmes.extend(progs)

    return all_channels, all_programmes


# --- 4. TP CHANNEL MODULE ---
def fetch_epg_tpchannel(target):
    epg_id = target["id"]
    offset = format_offset_str(target.get("utc_offset", "+0700"))
    tz_info = get_tz_from_offset(offset)
    channels = [{"id": epg_id, "name": target["name"]}]
    programmes = []

    today_local = get_now_in_channel_tz(offset)
    date_param = f"{today_local.year + 543}-{today_local.strftime('%m-%d')}"
    today_str = today_local.strftime("%Y-%m-%d")

    api_url = f"https://www.tpchannel.org/tv/schedule/get-by-date?master_type_id=2&date={date_param}"
    try:
        res = HTTP_SESSION.get(
            api_url,
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": target["url"]},
            timeout=12,
        )
        if res.status_code == 200:
            data = res.json()

            items = []
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                items = data.get("data", []) or data.get("result", [])

            extracted = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                t_raw = item.get("starttime") or item.get("time")
                title = item.get("title_th") or item.get("title") or item.get("program_name")

                if t_raw and title:
                    t_str = str(t_raw).strip()
                    if len(t_str) >= 5:
                        clean_time = t_str.replace(".", ":")[:5]
                        if re.match(r"^\d{2}:\d{2}$", clean_time):
                            extracted.append((clean_time, clean_text_str(title)))
                            continue

                    match = TIME_PATTERN_HM.search(t_str)
                    if match:
                        extracted.append((match.group(1).replace(".", ":").zfill(5)[:5], clean_text_str(title)))

            for i in range(len(extracted)):
                t_str, title = extracted[i]
                try:
                    start_dt = datetime.strptime(f"{today_str} {t_str}", "%Y-%m-%d %H:%M").replace(tzinfo=tz_info)
                    if i + 1 < len(extracted):
                        stop_dt = datetime.strptime(f"{today_str} {extracted[i + 1][0]}", "%Y-%m-%d %H:%M").replace(tzinfo=tz_info)
                        if stop_dt <= start_dt:
                            stop_dt += timedelta(days=1)
                    else:
                        stop_dt = start_dt + timedelta(hours=1)

                    programmes.append({
                        "channel": epg_id,
                        "start": format_xmltv_date(start_dt, offset),
                        "stop": format_xmltv_date(stop_dt, offset),
                        "title": title,
                        "desc": "",
                        "lang": "th",
                    })
                except Exception:
                    continue

            print(f"[✓] TP Channel: Successfully loaded {len(programmes)} programs!")
    except Exception as e:
        print(f"[!] TP Channel Error: {e}")

    return channels, programmes


# --- 5. CLTV36 MODULE ---
def _extract_cltv36_channel_logo(soup):
    for sel in [
        ".site-branding img[src]",
        ".custom-logo-link img[src]",
        "header img[src*='logo' i]",
        "header img[src]",
    ]:
        img = soup.select_one(sel)
        if img:
            for attr in ("src", "data-src"):
                val = extract_icon_from_any(img.get(attr) or "")
                if val and "localhost" not in val:
                    return val

    og_img = soup.find("meta", property="og:image")
    if og_img and og_img.get("content"):
        val = extract_icon_from_any(og_img.get("content"))
        if val and "localhost" not in val:
            return val

    return ""


def _extract_cltv36_poster(sec):
    for a_tag in sec.select("a[href]"):
        href_clean = clean_url_str(a_tag.get("href", ""))
        if href_clean and "/wp-content/uploads/" in href_clean and "localhost" not in href_clean:
            return href_clean

    img_tag = sec.find("img")
    if img_tag:
        srcset = img_tag.get("srcset") or ""
        if srcset:
            candidates = []
            for part in srcset.split(","):
                tokens = part.strip().split()
                if tokens:
                    u = clean_url_str(tokens[0])
                    if u and "localhost" not in u:
                        w = 0
                        if len(tokens) > 1 and tokens[1].endswith("w"):
                            try:
                                w = int(tokens[1][:-1])
                            except ValueError:
                                w = 0
                        candidates.append((w, u))
            if candidates:
                candidates.sort(key=lambda x: x[0], reverse=True)
                return candidates[0][1]

        src_clean = clean_url_str(img_tag.get("src", ""))
        if src_clean and "localhost" not in src_clean:
            return src_clean

    return ""


def fetch_epg_cltv36(target):
    epg_id = target["id"]
    offset = format_offset_str(target.get("utc_offset", "+0800"))
    channel_logo = ""
    programmes = []
    seen_entries = set()

    today_local = get_now_in_channel_tz(offset)
    base_date = today_local.date()
    target_weekday_name = today_local.strftime("%A").upper()
    is_weekend = today_local.weekday() >= 5

    try:
        res = HTTP_SESSION.get(target["url"], timeout=15)
        if res.status_code == 200:
            soup = BeautifulSoup(res.text, "html.parser")
            channel_logo = _extract_cltv36_channel_logo(soup)

            retired_heading = soup.find(
                lambda tag: tag.name in ["h2", "h3"] and "RETIRED" in tag.get_text().upper()
            )

            sections = soup.select("section.elementor-section")
            if not sections:
                sections = soup.select(".elementor-widget-wrap.elementor-element-populated")

            for sec in sections:
                if retired_heading and retired_heading in sec.parents:
                    continue

                h2_tag = sec.find(["h2", "h3"], class_="elementor-heading-title")
                if not h2_tag:
                    continue

                title = clean_text_str(h2_tag.get_text(strip=True))
                if not title or "RETIRED" in title.upper() or title.upper() == "CLTV PROGRAMS":
                    continue

                poster_url = _extract_cltv36_poster(sec)

                strong_tags = sec.find_all("strong")
                schedule_blocks = []

                for strong in strong_tags:
                    s_text = strong.get_text(strip=True)
                    if TIME_PATTERN_AMPM.search(s_text) or any(
                        d in s_text.upper()
                        for d in ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY", "DAILY", "MON - FRI"]
                    ):
                        schedule_blocks.append(s_text)

                if not schedule_blocks:
                    schedule_blocks.append(sec.get_text(" ", strip=True))

                desc_text = ""
                for p in sec.find_all("p"):
                    p_str = p.get_text(strip=True)
                    if p_str and not TIME_PATTERN_AMPM.search(p_str) and not any(
                        d in p_str.upper() for d in ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]
                    ):
                        if len(p_str) > 15 and p_str not in schedule_blocks:
                            desc_text = clean_text_str(p_str)
                            break

                for sched_str in schedule_blocks:
                    upper_sched = sched_str.upper()

                    is_match_day = False
                    if "DAILY" in upper_sched or target_weekday_name in upper_sched:
                        is_match_day = True
                    elif ("MONDAY - FRIDAY" in upper_sched or "MON - FRI" in upper_sched or "MONDAY – FRIDAY" in upper_sched) and not is_weekend:
                        is_match_day = True
                    elif ("MONDAY - SATURDAY" in upper_sched or "MONDAY – SATURDAY" in upper_sched) and target_weekday_name != "SUNDAY":
                        is_match_day = True
                    elif not any(day in upper_sched for day in ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]):
                        is_match_day = True

                    if not is_match_day:
                        continue

                    norm_sched = sched_str.replace("–", "-")
                    norm_sched = re.sub(
                        r"(\b\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2}\s*(AM|PM))",
                        r"\1 \3 - \2",
                        norm_sched,
                        flags=re.IGNORECASE,
                    )

                    time_matches = TIME_PATTERN_AMPM.findall(norm_sched.replace("NN", "PM").replace("nn", "pm"))

                    for idx in range(0, len(time_matches) - 1, 2):
                        try:
                            start_str = time_matches[idx].upper().replace(" ", "")
                            stop_str = time_matches[idx + 1].upper().replace(" ", "")

                            start_time = datetime.strptime(start_str.zfill(7), "%I:%M%p").time()
                            stop_time = datetime.strptime(stop_str.zfill(7), "%I:%M%p").time()

                            start_dt = datetime.combine(base_date, start_time).replace(tzinfo=today_local.tzinfo)
                            stop_dt = datetime.combine(base_date, stop_time).replace(tzinfo=today_local.tzinfo)

                            if stop_dt <= start_dt:
                                stop_dt += timedelta(days=1)

                            start_fmt = format_xmltv_date(start_dt, offset)
                            stop_fmt = format_xmltv_date(stop_dt, offset)
                            dedup_key = (start_fmt, stop_fmt, title.lower())
                            if dedup_key in seen_entries:
                                continue
                            seen_entries.add(dedup_key)

                            programmes.append({
                                "channel": epg_id,
                                "start": start_fmt,
                                "stop": stop_fmt,
                                "title": title,
                                "desc": desc_text,
                                "icon": poster_url,
                                "lang": "en",
                            })
                        except Exception:
                            pass

            programmes.sort(key=lambda x: x["start"])
            print(f"[✓] CLTV36: Successfully loaded {len(programmes)} programs for today ({target_weekday_name})!")
    except Exception as e:
        print(f"[!] CLTV36 Error: {e}")

    channels = [{"id": epg_id, "name": target["name"], "icon": channel_logo}]
    return channels, programmes


# --- 6. MNC VISION MODULE ---
def get_mnc_channel_options():
    url = "https://www.mncvision.id/schedule/table"
    EXCLUDED_MNC_IDS = {
        "12", "13", "14", "19", "20", "22", "23", "78", "80", "81", "82", "83", "84", "87", "89", "97", "103", "106", "107",
        "110", "113", "115", "116", "118", "160", "161", "167", "205", "240", "248", "330", "331", "352", "355", "357", "406",
        "409", "415", "417", "418", "419", "427", "428", "430", "431", "432", "433", "434", "437", "438", "446", "447",
    }

    channels = []
    try:
        res = HTTP_SESSION.get(url, timeout=25)
        if res.status_code == 200:
            soup = BeautifulSoup(res.text, "html.parser")
            select = soup.find("select", {"name": "fchannel"}) or soup.find("select", {"id": "fchannel"})
            if select:
                for opt in select.find_all("option"):
                    val = opt.get("value")
                    raw_name = clean_text_str(opt.get_text())
                    if val and str(val) != "0" and raw_name and "Pilih Channel" not in raw_name and "Toggle" not in raw_name:
                        if str(val) in EXCLUDED_MNC_IDS:
                            continue

                        clean_channel_name = re.sub(r"\s*-\s*\[.*?\]", "", raw_name).strip()
                        slug = re.sub(r"[-\s]+", "-", re.sub(r"[^\w\s-]", "", clean_channel_name.lower().strip()))
                        slug_id = f"MNC_{slug}_{val}.id"

                        channels.append({
                            "code": str(val),
                            "clean_name": clean_channel_name,
                            "slug_id": slug_id,
                        })
    except Exception as e:
        print(f"[!] Failed to retrieve the channel list: {e}")
    return channels


def fetch_single_mnc_epg(ch_info):
    offset = "+0700"
    tz_info = get_tz_from_offset(offset)
    today_str = get_now_in_channel_tz(offset).strftime("%Y-%m-%d")
    mnc_headers = {
        "User-Agent": HEADERS["User-Agent"],
        "Origin": "https://www.mncvision.id",
        "Referer": "https://www.mncvision.id/schedule/table",
    }

    programmes = []
    seen_prog_keys = set()
    ch_id = ch_info["slug_id"]
    ch_name = ch_info["clean_name"]

    local_session = create_robust_session(HEADERS)

    for startno in [0, 50, 100]:
        try:
            if startno == 0:
                post_url = "https://www.mncvision.id/schedule/table"
                payload = {
                    "search_model": "channel",
                    "af0rmelement": "aformelement",
                    "fdate": today_str,
                    "fchannel": ch_info["code"],
                    "submit": "Cari",
                }
                res = HTTP_SESSION.post(post_url, data=payload, headers=mnc_headers, timeout=35)
            else:
                get_url = f"https://www.mncvision.id/schedule/table/startno/{startno}"
                res = local_session.get(get_url, headers=mnc_headers, timeout=25)

            if res.status_code != 200:
                break

            soup = BeautifulSoup(res.text, "html.parser")
            table = soup.find("table", class_=re.compile(r"table", re.I)) or soup.find("table")

            if not table:
                break

            rows = table.find_all("tr")[1:]
            if not rows:
                break

            for row in rows:
                cols = row.find_all(["td", "th"])
                if len(cols) >= 2:
                    time_str = clean_text_str(cols[0].get_text())
                    title_str = clean_text_str(cols[1].get_text())
                    duration_str = clean_text_str(cols[2].get_text()) if len(cols) >= 3 else ""

                    if time_str and title_str and "Toggle navigation" not in title_str and "Jadwal Tidak Ditemukan" not in title_str:
                        match = TIME_PATTERN_HM.search(time_str)
                        if match:
                            t_clean = match.group(1).replace(".", ":").zfill(5)[:5]
                            try:
                                start_dt = datetime.strptime(f"{today_str} {t_clean}", "%Y-%m-%d %H:%M").replace(tzinfo=tz_info)
                                stop_dt = start_dt + timedelta(hours=1)
                                dur_match = re.search(r"(\d{2}):(\d{2})", duration_str)
                                if dur_match:
                                    h_dur, m_dur = int(dur_match.group(1)), int(dur_match.group(2))
                                    stop_dt = start_dt + timedelta(hours=h_dur, minutes=m_dur)
                                    if stop_dt <= start_dt:
                                        stop_dt += timedelta(days=1)

                                start_formatted = format_xmltv_date(start_dt, offset)
                                unique_key = (start_formatted, title_str.lower())

                                if unique_key not in seen_prog_keys:
                                    seen_prog_keys.add(unique_key)
                                    programmes.append({
                                        "channel": ch_id,
                                        "start": start_formatted,
                                        "stop": format_xmltv_date(stop_dt, offset),
                                        "title": title_str,
                                        "desc": "",
                                        "lang": "id",
                                    })
                            except Exception:
                                continue

            if len(rows) < 50:
                break

        except Exception:
            break

    if programmes:
        print(f"[✓] MNC Vision [{ch_name}]: Successfully loaded {len(programmes)} programs.")
        return [{"id": ch_id, "name": ch_name}], programmes

    return [], []


def fetch_all_mncvision_parallel():
    channels_list = get_mnc_channel_options()
    if not channels_list:
        return [], []

    print(f"[*] Starting parallel EPG extraction for {len(channels_list)} MNC Vision channels...")
    all_channels, all_programmes = [], []
    with ThreadPoolExecutor(max_workers=20) as executor:
        results = executor.map(fetch_single_mnc_epg, channels_list)
        for ch_list, progs in results:
            if progs:
                all_channels.extend(ch_list)
                all_programmes.extend(progs)

    print(f"[✓] MNC Vision: Successfully extracted {len(all_channels)} active channels & {len(all_programmes)} programs!")
    return all_channels, all_programmes


# --- 7. QAZAQSTAN NETWORK MODULE ---
QAZAQSTAN_HTML_CACHE = {}
QAZAQSTAN_CACHE_LOCK = threading.Lock()


def _extract_qazaqstan_from_livewire(soup, today_str):
    extracted = []
    for el in soup.find_all(attrs={"wire:snapshot": True}):
        raw_snap = el.get("wire:snapshot")
        if not raw_snap:
            continue
        try:
            snap = json.loads(html.unescape(raw_snap))
        except Exception:
            continue

        data = snap.get("data") if isinstance(snap, dict) else None
        if not isinstance(data, dict) or "schedule" not in data:
            continue

        selected_date = str(data.get("selectedDate") or "").strip()
        if selected_date and selected_date != today_str:
            continue

        extracted = []

        def _walk_items(node):
            if isinstance(node, dict):
                if "title" in node and "time" in node:
                    extracted.append(node)
                for v in node.values():
                    _walk_items(v)
            elif isinstance(node, list):
                for item in node:
                    _walk_items(item)

        _walk_items(data.get("schedule"))
        if extracted:
            break

    results = []
    for item in extracted:
        t_raw = str(item.get("time") or "").strip()
        title_raw = str(item.get("title") or "").strip()
        desc_raw = item.get("description")
        img_raw = item.get("image")

        if isinstance(desc_raw, (dict, list)):
            desc_raw = ""
        if isinstance(img_raw, (dict, list)):
            img_raw = ""

        match = TIME_PATTERN_HM.search(t_raw)
        if not match or not title_raw:
            continue

        t_str = match.group(1).replace(".", ":").zfill(5)[:5]
        clean_title = re.sub(r"(онлайн көру|live|эфирде)", "", title_raw, flags=re.IGNORECASE)
        clean_title = clean_text_str(clean_title)
        if not clean_title or len(clean_title) < 2:
            continue

        desc_clean = clean_text_str(str(desc_raw or ""))
        if re.fullmatch(r"қазір\s*эфирде", desc_clean, flags=re.IGNORECASE):
            desc_clean = ""

        icon_clean = extract_icon_from_any(str(img_raw or ""))

        results.append({
            "start_str": t_str,
            "title": clean_title,
            "desc": desc_clean if desc_clean != clean_title else "",
            "icon": icon_clean,
        })

    return results


def _extract_qazaqstan_from_dom(soup):
    items = soup.select("div.program-item, div.flex.items-center.justify-between.w-full")
    raw_progs = []
    genre_keywords = [
        "деректі фильм", "деректі фильмдер", "телехикая", "телехикаялар", "бағдарлама", "бағдарламалар",
        "мультхикая", "мультхикаялар", "мегажоба", "мегажобалар", "көркем фильм", "көркем фильмдер",
        "ақпараттық-саяси бағдарлама",
    ]

    for item in items:
        time_elem = item.select_one(".font-bold.text-h5, .font-bold.text-h3, .font-bold.text-h2, [class*='text-h5'], [class*='font-bold']")
        time_text = time_elem.get_text(" ", strip=True) if time_elem else ""
        match = TIME_PATTERN_HM.search(time_text) or TIME_PATTERN_HM.search(item.get_text(" ", strip=True))
        if not match:
            continue

        t_str = match.group(1).replace(".", ":").zfill(5)[:5]
        title_elem = item.select_one(".program-title, [class*='program-title']")
        raw_title = clean_text_str(title_elem.get_text(" ", strip=True)) if title_elem else ""

        if not raw_title:
            for b in item.select("div.font-bold, [class*='font-bold']"):
                b_text = clean_text_str(b.get_text(" ", strip=True))
                if b_text and not TIME_PATTERN_HM.search(b_text) and "онлайн көру" not in b_text.lower():
                    raw_title = b_text
                    break

        clean_title = re.sub(r"^[–\-\:\s\.\,]+|[–\-\:\s\.\,]+$", "", raw_title)
        clean_title = re.sub(r"(онлайн көру|live|эфирде|қазір)", "", clean_title, flags=re.IGNORECASE)
        clean_title = clean_text_str(clean_title)

        if clean_title and len(clean_title) >= 2 and not TIME_PATTERN_HM.match(clean_title):
            desc_text = ""
            genre_match = re.findall(r"\(([^()]+)\)", clean_title)
            if genre_match:
                matched_genres = [
                    g.strip() for g in genre_match
                    if any(kw in g.lower() for kw in genre_keywords)
                ]
                if matched_genres:
                    desc_text = " / ".join(matched_genres)

            raw_progs.append({
                "start_str": t_str,
                "title": clean_title,
                "desc": desc_text if desc_text != clean_title else "",
                "icon": "",
            })

    return raw_progs


def fetch_epg_qazaqstan(target):
    epg_id = target["id"]
    offset = format_offset_str(target.get("utc_offset", "+0500"))
    tz_info = get_tz_from_offset(offset)
    channels = [{"id": epg_id, "name": target["name"]}]
    programmes = []

    today_dt = get_now_in_channel_tz(offset)
    today_str = today_dt.strftime("%Y-%m-%d")
    base_url = target["url"].rstrip("/")

    candidate_bases = []
    if base_url.endswith(today_str):
        candidate_bases.append(base_url)
    else:
        candidate_bases.extend([f"{base_url}/{today_str}", base_url])

    candidate_urls = []
    for b_url in candidate_bases:
        candidate_urls.append(b_url)
        proxy_u = f"https://iptv-playlist.sulthan-pamenan.workers.dev/?url={quote(b_url, safe='')}"
        if proxy_u not in candidate_urls:
            candidate_urls.append(proxy_u)

    for url in candidate_urls:
        cache_key = (url, today_str)
        with QAZAQSTAN_CACHE_LOCK:
            cached_html = QAZAQSTAN_HTML_CACHE.get(cache_key)

        try:
            if cached_html is not None:
                html_text = cached_html
            else:
                res = HTTP_SESSION.get(
                    url,
                    headers={
                        "Referer": base_url,
                        "Cache-Control": "no-cache",
                    },
                    timeout=15,
                )
                res.raise_for_status()
                html_text = res.text
                with QAZAQSTAN_CACHE_LOCK:
                    QAZAQSTAN_HTML_CACHE[cache_key] = html_text

            soup = BeautifulSoup(html_text, "html.parser")

            raw_progs = _extract_qazaqstan_from_livewire(soup, today_str)
            if not raw_progs:
                raw_progs = _extract_qazaqstan_from_dom(soup)

            if raw_progs:
                dedup_raw = []
                seen_raw = set()
                for r in raw_progs:
                    key = (r["start_str"], r["title"].lower())
                    if key not in seen_raw:
                        seen_raw.add(key)
                        dedup_raw.append(r)

                for i, curr in enumerate(dedup_raw):
                    t_str = curr["start_str"]
                    try:
                        start_dt = datetime.strptime(f"{today_str} {t_str}", "%Y-%m-%d %H:%M").replace(tzinfo=tz_info)
                        if i + 1 < len(dedup_raw):
                            stop_dt = datetime.strptime(
                                f"{today_str} {dedup_raw[i + 1]['start_str']}", "%Y-%m-%d %H:%M"
                            ).replace(tzinfo=tz_info)
                            if stop_dt <= start_dt:
                                stop_dt += timedelta(days=1)
                        else:
                            stop_dt = start_dt + timedelta(hours=1)

                        prog_obj = {
                            "channel": epg_id,
                            "start": format_xmltv_date(start_dt, offset),
                            "stop": format_xmltv_date(stop_dt, offset),
                            "title": curr["title"],
                            "desc": curr["desc"],
                            "lang": "kk",
                        }
                        if curr.get("icon"):
                            prog_obj["icon"] = curr["icon"]

                        programmes.append(prog_obj)
                    except Exception:
                        continue

                if programmes:
                    print(f"[✓] {target['name']}: Successfully loaded {len(programmes)} programs.")
                    break
        except Exception:
            continue

    return channels, programmes


# --- 8. RED BULL TV MODULE ---
def _resolve_redbull_media_url(media_resources, keys, size_spec="im:i:w_1280,h_720,q_80"):
    if not isinstance(media_resources, dict):
        return ""
    for key in keys:
        entry = media_resources.get(key)
        raw_url = extract_icon_from_any(entry)
        if raw_url:
            if "{im}" in raw_url:
                return raw_url.replace("{im}", size_spec)
            return raw_url
    return ""


def fetch_single_redbull_channel(t):
    rrn = t["rrn"]
    offset = format_offset_str(t.get("utc_offset", "+0700"))
    local_tz = get_tz_from_offset(offset)
    rb_headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "id,en-US;q=0.9,en;q=0.8",
        "Origin": "https://www.redbull.tv",
        "Referer": "https://www.redbull.tv/",
    }

    candidate_urls = [
        f"https://tv-api.redbull.com/guides/v5.1/rbtv/en/id/{rrn}",
        f"https://tv-api.redbull.com/products/v5.3/rbtv/en/id/{rrn}",
    ]

    ch_icon = ""
    programmes = []
    seen_slots = set()
    parsed_slots = []

    for api_url in candidate_urls:
        try:
            res = HTTP_SESSION.get(api_url, headers=rb_headers, timeout=12)
            if res.status_code != 200 or not res.text:
                continue

            data = res.json()
            if not isinstance(data, dict):
                continue

            if not ch_icon:
                ch_icon = _resolve_redbull_media_url(
                    data.get("media_resources"),
                    ["rbtv_display_logo_widescreen", "rbtv_display_art_landscape", "rbtv_background_landscape"],
                    size_spec="im:i:w_300,h_150,q_85",
                )

            cards = data.get("cards")
            if not isinstance(cards, list) and isinstance(data.get("data"), dict):
                cards = data["data"].get("cards") or data["data"].get("items") or []

            if not isinstance(cards, list):
                continue

            for item in cards:
                if not isinstance(item, dict):
                    continue

                title = clean_text_str(item.get("title") or "")
                subtitle = clean_text_str(item.get("subheading") or "")
                desc = clean_text_str(item.get("long_description") or item.get("short_description") or "")
                start_iso = item.get("start_time")
                end_iso = item.get("end_time")

                if not start_iso or not title:
                    continue

                try:
                    start_dt = parse_iso_to_tz(start_iso, local_tz)
                    if not start_dt:
                        continue
                    if end_iso:
                        end_dt = parse_iso_to_tz(end_iso, local_tz) or (start_dt + timedelta(hours=1))
                    elif item.get("duration"):
                        end_dt = start_dt + timedelta(milliseconds=int(item["duration"]))
                    else:
                        end_dt = start_dt + timedelta(hours=1)

                    if end_dt <= start_dt:
                        end_dt = start_dt + timedelta(minutes=30)
                except Exception:
                    continue

                start_fmt = format_xmltv_date(start_dt, offset)
                stop_fmt = format_xmltv_date(end_dt, offset)
                slot_key = (start_fmt, stop_fmt, title.lower())
                if slot_key in seen_slots:
                    continue
                seen_slots.add(slot_key)

                prog_icon = _resolve_redbull_media_url(
                    item.get("media_resources"),
                    ["rbtv_display_art_landscape", "rbtv_display_art_portrait", "rbtv_display_art_banner"],
                    size_spec="im:i:w_1280,h_720,q_80",
                )

                parsed_slots.append((
                    start_dt.astimezone(timezone.utc),
                    end_dt.astimezone(timezone.utc),
                    {
                        "channel": t["id"],
                        "start": start_fmt,
                        "stop": stop_fmt,
                        "title": title,
                        "subtitle": subtitle if subtitle.lower() != title.lower() else "",
                        "desc": desc,
                        "icon": prog_icon,
                        "lang": "en",
                    },
                ))

            if parsed_slots:
                parsed_slots.sort(key=lambda x: (x[0], x[1]))
                programmes = [p for _, _, p in parsed_slots]
                print(f"[✓] Red Bull TV [{t['name']}]: Successfully loaded {len(programmes)} programs.")
                break

        except Exception as e:
            print(f"[!] Red Bull TV Error [{t['name']}] ({api_url}): {e}")

    ch_obj = {"id": t["id"], "name": t["name"]}
    if ch_icon:
        ch_obj["icon"] = ch_icon

    return ch_obj, programmes


def fetch_epg_redbull_all(targets):
    if not targets:
        return [], []
    channels = []
    all_programmes = []
    with ThreadPoolExecutor(max_workers=min(9, len(targets))) as executor:
        results = executor.map(fetch_single_redbull_channel, targets)
        for ch_info, progs in results:
            if progs:
                channels.append(ch_info)
                all_programmes.extend(progs)
    return channels, all_programmes


# --- 9. KBS WORLD MODULE ---
KBSWORLD_TIME_ADD_MAP = {
    "-1100": "-20", "-1000": "-19", "-0900": "-18", "-0800": "-17", "-0700": "-16", "-0600": "-15", "-0500": "-14", "-0400": "-13",
    "-0300": "-12", "-0200": "-11", "-0100": "-10", "+0000": "-9", "+0100": "-8", "+0200": "-7", "+0300": "-6", "+0400": "-5",
    "+0500": "-4", "+0530": "99", "+0600": "-3", "+0700": "-2", "+0800": "-1", "+0900": "0", "+1000": "1", "+1100": "2", "+1200": "3",
}


def _kbs_time_add_from_offset(offset_str):
    norm = format_offset_str(offset_str)
    return KBSWORLD_TIME_ADD_MAP.get(norm, "-2")


def _extract_kbsworld_channel_logo(soup):
    if soup is None:
        return ""
    logo_img = soup.select_one("header img[src*='logo_world'], .logo-box img[src]")
    if logo_img:
        src_val = extract_icon_from_any(logo_img.get("src") or "")
        if src_val:
            return src_val
    og_img = soup.find("meta", property="og:image")
    if og_img and og_img.get("content"):
        return extract_icon_from_any(og_img.get("content"))
    return ""


def _parse_kbsworld_list_html(html_text, target_date, tz_info, offset_str, epg_id):
    soup = BeautifulSoup(html_text, "html.parser")
    ch_logo = _extract_kbsworld_channel_logo(soup)
    raw_items = []

    for li in soup.select("ul.schedule-list > li.twice-tab"):
        time_el = li.select_one(".time-wrap .time")
        time_raw = clean_text_str(time_el.get_text(" ", strip=True)) if time_el else ""
        t_match = TIME_PATTERN_HM.search(time_raw)
        if not t_match:
            continue
        t_str = t_match.group(1).replace(".", ":").zfill(5)[:5]

        title_el = li.select_one(".title")
        if not title_el:
            continue

        ep_el = title_el.select_one(".episode")
        ep_text = clean_text_str(ep_el.get_text(" ", strip=True)) if ep_el else ""
        if ep_el:
            ep_el.decompose()

        title_base = clean_text_str(title_el.get_text(" ", strip=True))
        if not title_base:
            continue

        if ep_text and ep_text.lower() not in title_base.lower():
            if ep_text.lower().startswith("ep"):
                full_title = f"{title_base} {ep_text}"
            else:
                full_title = f"{title_base} Ep.{ep_text}"
        else:
            full_title = title_base

        genre_el = li.select_one(".genre")
        category_str = clean_xml_text(genre_el.get_text(" ", strip=True)) if genre_el else ""

        desc_el = li.select_one(".text")
        desc_str = clean_xml_text(desc_el.get_text(" ", strip=True)) if desc_el else ""

        img_el = li.select_one(".img_wrap img[src]")
        prog_icon = extract_icon_from_any(img_el.get("src") or "") if img_el else ""

        try:
            start_dt = datetime.strptime(f"{target_date.strftime('%Y-%m-%d')} {t_str}", "%Y-%m-%d %H:%M").replace(
                tzinfo=tz_info
            )
        except ValueError:
            continue

        raw_items.append({
            "start_dt": start_dt,
            "title": clean_xml_text(full_title),
            "subtitle": clean_xml_text(ep_text),
            "desc": desc_str,
            "category": category_str,
            "icon": prog_icon,
        })

    programmes = []
    if raw_items:
        raw_items.sort(key=lambda x: x["start_dt"])
        seen_keys = set()

        for idx, curr in enumerate(raw_items):
            start_dt = curr["start_dt"]
            if idx + 1 < len(raw_items):
                stop_dt = raw_items[idx + 1]["start_dt"]
                if stop_dt <= start_dt:
                    stop_dt += timedelta(days=1)
            else:
                stop_dt = start_dt + timedelta(hours=1)

            start_fmt = format_xmltv_date(start_dt, offset_str)
            stop_fmt = format_xmltv_date(stop_dt, offset_str)
            dedup_key = (start_fmt, curr["title"].lower())
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            prog_entry = {
                "channel": epg_id,
                "start": start_fmt,
                "stop": stop_fmt,
                "title": curr["title"],
                "desc": curr["desc"],
                "lang": "en",
            }
            if curr["subtitle"]:
                prog_entry["subtitle"] = curr["subtitle"]
            if curr["category"]:
                prog_entry["category"] = curr["category"]
            if curr["icon"]:
                prog_entry["icon"] = curr["icon"]

            programmes.append(prog_entry)

    return ch_logo, programmes


def _fetch_kbsworld_fallback_db(epg_id, offset_str, tz_info, start_date_str, end_date_str):
    programmes = []
    url = "https://kbsworld.kbs.co.kr/schedule/down_schedule_db.php"
    headers = {
        "User-Agent": HEADERS["User-Agent"],
        "Referer": "https://kbsworld.kbs.co.kr/schedule/list.php",
    }
    params = {
        "wlang": "e",
        "down_time_add": _kbs_time_add_from_offset(offset_str),
        "start_date": start_date_str,
        "end_date": end_date_str,
    }

    response = HTTP_SESSION.get(url, headers=headers, params=params, timeout=20)
    response.raise_for_status()

    dfs = pd.read_html(io.StringIO(response.text))
    if not dfs or len(dfs[0]) == 0:
        return programmes

    df = dfs[0]
    for row in df.itertuples(index=False):
        try:
            date_str = str(row.Date).strip()
            time_str = str(getattr(row, "_1")).strip()

            title_base = str(getattr(row, "Title", "")).strip()
            if not title_base or title_base.lower() == "nan":
                continue

            ep_info = ""
            for col_name in df.columns:
                col_str = str(col_name).lower()
                if col_str in ["title", "synop", "duration", "date", "_1"]:
                    continue

                if any(k in col_str for k in ["sub", "ep", "episode", "number"]) or col_str == "no":
                    val = str(getattr(row, str(col_name), "")).strip()
                    if val and val.lower() not in ["nan", "none", ""]:
                        if not ep_info:
                            ep_info = val
                        elif val not in ep_info:
                            ep_info += f" {val}"

            if ep_info:
                ep_info = re.sub(r"(\d+)\.0\b", r"\1", ep_info)

            if ep_info and ep_info.lower() not in title_base.lower():
                if not ep_info.lower().startswith("ep"):
                    title = f"{title_base} Ep.{ep_info}"
                else:
                    title = f"{title_base} {ep_info}"
            else:
                title = title_base

            synop_val = getattr(row, "Synop", "")
            synop = clean_xml_text(str(synop_val).strip()) if pd.notna(synop_val) else ""

            duration_val = getattr(row, "Duration", 30)
            duration_min = int(duration_val) if pd.notna(duration_val) else 30

            dt_start = datetime.strptime(f"{date_str} {time_str}", "%Y%m%d %H:%M").replace(tzinfo=tz_info)
            dt_end = dt_start + timedelta(minutes=duration_min)

            prog_obj = {
                "channel": epg_id,
                "start": format_xmltv_date(dt_start, offset_str),
                "stop": format_xmltv_date(dt_end, offset_str),
                "title": clean_xml_text(title),
                "desc": synop,
                "lang": "en",
            }
            if ep_info:
                prog_obj["subtitle"] = clean_xml_text(ep_info)

            programmes.append(prog_obj)
        except Exception:
            continue

    return programmes


def fetch_epg_kbsworld(target):
    epg_id = target["id"]
    offset_str = format_offset_str(target.get("utc_offset", "+0700"))
    time_add_val = _kbs_time_add_from_offset(offset_str)
    tz_info = get_tz_from_offset(offset_str)

    now_local = get_now_in_channel_tz(offset_str)
    base_date = now_local.date()

    channel_logo = ""
    all_programmes = []

    try:
        HTTP_SESSION.get(
            "https://kbsworld.kbs.co.kr/schedule/list.php",
            headers={"Referer": "https://kbsworld.kbs.co.kr/schedule/list.php"},
            timeout=12,
        )
        for day_offset in range(0, 4):
            d_curr = base_date + timedelta(days=day_offset)
            sdate_str = d_curr.strftime("%Y-%m-%d")
            try:
                res = HTTP_SESSION.get(
                    "https://kbsworld.kbs.co.kr/schedule/list.php",
                    params={"lang": "e", "time_add": time_add_val, "sdate": sdate_str},
                    headers={"Referer": "https://kbsworld.kbs.co.kr/schedule/list.php"},
                    timeout=15,
                )
                if res.status_code == 200 and res.text:
                    logo_found, day_progs = _parse_kbsworld_list_html(
                        res.text, d_curr, tz_info, offset_str, epg_id
                    )
                    if logo_found and not channel_logo:
                        channel_logo = logo_found
                    all_programmes.extend(day_progs)
            except Exception:
                continue

        if not all_programmes:
            start_str = (base_date - timedelta(days=1)).strftime("%Y-%m-%d")
            end_str = (base_date + timedelta(days=7)).strftime("%Y-%m-%d")
            all_programmes = _fetch_kbsworld_fallback_db(
                epg_id, offset_str, tz_info, start_str, end_str
            )

        print(f"[✓] KBS World: Successfully loaded {len(all_programmes)} programs.")
    except Exception as e:
        print(f"[!] KBS World Error: {e}")

    ch_obj = {"id": epg_id, "name": target["name"]}
    if channel_logo:
        ch_obj["icon"] = channel_logo

    return [ch_obj], all_programmes


# --- ROUTER & EXECUTION ---
def process_single_target(target):
    t_id = target.get("id", "")
    if "rrn" in target:
        return fetch_single_redbull_channel(target)
    if t_id == "TPChannel.th":
        return fetch_epg_tpchannel(target)
    if t_id == "CLTV36.ph":
        return fetch_epg_cltv36(target)
    if t_id == "KBSWorld.id":
        return fetch_epg_kbsworld(target)
    if t_id.startswith("Indonesiana_"):
        return fetch_epg_indonesiana(target)
    if t_id.endswith(".kz"):
        return fetch_epg_qazaqstan(target)
    return [], []


def _append_results(all_channels, all_programmes, ch_list, progs):
    if ch_list:
        all_channels.extend(ch_list)
    if progs:
        all_programmes.extend(progs)


def _write_channels_xml(tv_elem, all_channels):
    seen_channels = set()
    for ch in all_channels:
        ch_id = ch.get("id")
        if not ch_id or ch_id in seen_channels:
            continue
        seen_channels.add(ch_id)
        c_elem = ET.SubElement(tv_elem, "channel", id=ch_id)
        ET.SubElement(c_elem, "display-name").text = clean_text_str(ch.get("name", ch_id))
        ch_icon_url = extract_icon_from_any(ch.get("icon", ""))
        if ch_icon_url:
            ET.SubElement(c_elem, "icon", src=ch_icon_url)
    return seen_channels


def _parse_xmltv_timestamp_utc(ts_str):
    parts = str(ts_str or "").strip().split()
    if not parts:
        return None
    dt_part = parts[0]
    tz_part = parts[1] if len(parts) > 1 else "+0000"
    try:
        naive_dt = datetime.strptime(dt_part, "%Y%m%d%H%M%S")
        return naive_dt.replace(tzinfo=get_tz_from_offset(tz_part)).astimezone(timezone.utc)
    except ValueError:
        return None


def _write_programmes_xml(tv_elem, all_programmes):
    now_utc = datetime.now(timezone.utc)
    cutoff_utc = now_utc - timedelta(hours=12)
    seen_programmes = set()
    sortable_programmes = []

    for p in all_programmes:
        start_dt_utc = _parse_xmltv_timestamp_utc(p.get("start"))
        stop_dt_utc = _parse_xmltv_timestamp_utc(p.get("stop"))

        if stop_dt_utc is not None and stop_dt_utc < cutoff_utc:
            continue

        title_val = str(p["title"]) if not isinstance(p["title"], (set, list, dict)) else " ".join(p["title"])
        cleaned_title = html.unescape(clean_text_str(title_val))
        if not cleaned_title:
            continue

        dedup_key = (p["channel"], p["start"], cleaned_title.lower())
        if dedup_key in seen_programmes:
            continue
        seen_programmes.add(dedup_key)

        sortable_programmes.append((
            start_dt_utc or datetime.max.replace(tzinfo=timezone.utc),
            stop_dt_utc or datetime.max.replace(tzinfo=timezone.utc),
            str(p.get("channel", "")),
            cleaned_title,
            p,
        ))

    sortable_programmes.sort(key=lambda item: (item[0], item[1], item[2], item[3].lower()))

    for _, _, _, cleaned_title, p in sortable_programmes:
        lang = p.get("lang", "en")
        p_elem = ET.SubElement(
            tv_elem,
            "programme",
            {"start": p["start"], "stop": p["stop"], "channel": p["channel"]},
        )
        ET.SubElement(p_elem, "title", lang=lang).text = cleaned_title

        if p.get("subtitle") and str(p["subtitle"]).strip():
            ET.SubElement(p_elem, "sub-title", lang=lang).text = html.unescape(clean_xml_text(p["subtitle"]))

        if p.get("desc") and str(p["desc"]).strip():
            desc_val = str(p["desc"]) if not isinstance(p["desc"], (set, list, dict)) else " ".join(p["desc"])
            cleaned_desc = html.unescape(clean_text_str(desc_val))
            if cleaned_desc:
                ET.SubElement(p_elem, "desc", lang=lang).text = cleaned_desc

        if p.get("category") and str(p["category"]).strip() and p.get("category") != "General":
            cat_val = str(p["category"])
            ET.SubElement(p_elem, "category", lang=lang).text = html.unescape(clean_text_str(cat_val))

        prog_icon_url = extract_icon_from_any(p.get("icon", ""))
        if prog_icon_url:
            ET.SubElement(p_elem, "icon", src=prog_icon_url)

    return seen_programmes


def generate_xmltv():
    print("=" * 60)
    print("[*] Starting EPG XMLTV Generation")
    print("=" * 60)

    tv_elem = ET.Element("tv", {"generator-info-name": "Universal Master EPG Generator"})
    all_channels, all_programmes = [], []

    # 1. Tivie.id (Parallel)
    tivie_chs, tivie_progs = fetch_all_tivie_parallel()
    _append_results(all_channels, all_programmes, tivie_chs, tivie_progs)

    # 2. Dens.TV (Parallel)
    dens_chs, dens_progs = fetch_all_dens_parallel()
    _append_results(all_channels, all_programmes, dens_chs, dens_progs)

    # 3. Red Bull TV (Parallel)
    redbull_targets = [t for t in EPG_TARGET_SOURCES if "rrn" in t]
    rb_chs, rb_progs = fetch_epg_redbull_all(redbull_targets)
    _append_results(all_channels, all_programmes, rb_chs, rb_progs)

    # 4. MNC Vision (Parallel)
    mnc_chs, mnc_progs = fetch_all_mncvision_parallel()
    _append_results(all_channels, all_programmes, mnc_chs, mnc_progs)

    # 5. Other Sources via Router (TP Channel, CLTV36, KBS World, Qazaqstan Network)
    other_targets = [
        t for t in EPG_TARGET_SOURCES
        if "rrn" not in t and not t["id"].startswith("Indonesiana_")
    ]
    if other_targets:
        with ThreadPoolExecutor(max_workers=min(6, len(other_targets))) as executor:
            for ch_list, progs in executor.map(process_single_target, other_targets):
                _append_results(all_channels, all_programmes, ch_list, progs)

    # 6. Indonesiana TV (Shared Token + Parallel Fetch)
    indonesiana_targets = [t for t in EPG_TARGET_SOURCES if t["id"].startswith("Indonesiana_")]
    indo_chs, indo_progs = fetch_all_indonesiana(indonesiana_targets)
    _append_results(all_channels, all_programmes, indo_chs, indo_progs)

    # 7 & 8. Serialize Channels & Programmes to XMLTV
    seen_channels = _write_channels_xml(tv_elem, all_channels)
    seen_programmes = _write_programmes_xml(tv_elem, all_programmes)

    try:
        ET.indent(tv_elem, space="  ")
    except AttributeError:
        pass

    ET.ElementTree(tv_elem).write("epg.xml", encoding="utf-8", xml_declaration=True)
    print("=" * 60)
    print(f"[SUCCESS] Successfully generated `epg.xml` with {len(seen_channels)} total channels & {len(seen_programmes)} programs!")
    print("=" * 60)


if __name__ == "__main__":
    generate_xmltv()

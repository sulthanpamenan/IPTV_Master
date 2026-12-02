import base64
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

FLS_DEFAULT_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"

_CACHE_IO_LOCK = threading.Lock()


def create_robust_session(headers=None):
    session = requests.Session()
    session.verify = False
    retries = Retry(
        total=3,
        backoff_factor=1.0,
        status_forcelist=[500, 502, 503, 504],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retries, pool_connections=20, pool_maxsize=20)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    if headers:
        session.headers.update(headers)
    return session


def clean_xml_text(val):
    if not val:
        return ""
    val_str = str(val)
    cleaned = "".join(
        ch
        for ch in val_str
        if (
            ch in ("\t", "\n", "\r")
            or (0x20 <= ord(ch) <= 0xD7FF)
            or (0xE000 <= ord(ch) <= 0xFFFD)
            or (0x10000 <= ord(ch) <= 0x10FFFF)
        )
    )
    cleaned = cleaned.replace("\xa0", " ")
    cleaned = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", " ", cleaned).strip()
    return re.sub(r"\s+", " ", cleaned)


def clean_text_str(val):
    return clean_xml_text(val)


def clean_url_str(val):
    if not val:
        return ""
    url_str = clean_xml_text(val)
    if url_str.startswith("//"):
        url_str = "https:" + url_str
    return url_str if url_str.startswith(("http://", "https://")) else ""


def extract_icon_from_any(val):
    if not val:
        return ""
    if isinstance(val, str):
        return clean_url_str(val)
    if isinstance(val, list):
        for entry in val:
            found = extract_icon_from_any(entry)
            if found:
                return found
        return ""
    if isinstance(val, dict):
        for key in [
            "url", "contentUrl", "default", "path", "src", "image_url", "thumbnail_url", "poster", "logo", "icon", "image", "thumbnail", "images",
        ]:
            if key in val and val.get(key):
                found = extract_icon_from_any(val.get(key))
                if found:
                    return found
    return ""


def parse_utc_offset_minutes(offset_str):
    raw = str(offset_str or "+0700").strip()
    match = re.match(r"^([+-])(\d{2}):?(\d{2})$", raw)
    if not match:
        return 7 * 60
    sign = -1 if match.group(1) == "-" else 1
    hours = int(match.group(2))
    minutes = int(match.group(3))
    return sign * (hours * 60 + minutes)


def get_tz_from_offset(offset_str):
    total_mins = parse_utc_offset_minutes(offset_str)
    return timezone(timedelta(minutes=total_mins))


def format_offset_str(offset_str):
    raw = str(offset_str or "+0700").strip()
    match = re.match(r"^([+-])(\d{2}):?(\d{2})$", raw)
    if not match:
        return "+0700"
    return f"{match.group(1)}{match.group(2)}{match.group(3)}"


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


def build_sequential_slots(items, get_start_dt, get_explicit_end_dt=None, default_duration=timedelta(hours=1)):
    rollover_entries = []
    day_offset = 0
    prev_raw_dt = None

    for item in items:
        raw_start = get_start_dt(item)
        if not isinstance(raw_start, datetime):
            continue

        if prev_raw_dt is not None and raw_start < prev_raw_dt:
            day_offset += 1
        prev_raw_dt = raw_start

        adj_start = raw_start + timedelta(days=day_offset) if day_offset else raw_start
        explicit_end = get_explicit_end_dt(item, adj_start) if callable(get_explicit_end_dt) else None
        if isinstance(explicit_end, datetime) and explicit_end <= adj_start:
            explicit_end += timedelta(days=1)

        rollover_entries.append((adj_start, explicit_end, item))

    slots = []
    count = len(rollover_entries)
    for idx, (start_dt, explicit_end, item) in enumerate(rollover_entries):
        if isinstance(explicit_end, datetime):
            stop_dt = explicit_end
        elif idx + 1 < count:
            next_start = rollover_entries[idx + 1][0]
            stop_dt = next_start + timedelta(days=1) if next_start <= start_dt else next_start
        else:
            stop_dt = start_dt + default_duration

        if stop_dt <= start_dt:
            stop_dt = start_dt + default_duration

        slots.append((start_dt, stop_dt, item))

    return slots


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


def extract_balanced_json_assignment(text, var_pattern, open_char, close_char):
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


def load_json_cache(cache_path, max_age_seconds=None):
    with _CACHE_IO_LOCK:
        if not os.path.exists(cache_path):
            return None
        try:
            if max_age_seconds is not None:
                age = time.time() - os.path.getmtime(cache_path)
                if age > max_age_seconds:
                    return None
            with open(cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None


def save_json_cache(cache_path, payload):
    with _CACHE_IO_LOCK:
        tmp_path = f"{cache_path}.tmp"
        try:
            cache_dir = os.path.dirname(cache_path)
            if cache_dir:
                os.makedirs(cache_dir, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, cache_path)
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass


def build_fls_headers(token=None):
    headers = {
        "accept": "application/json, text/plain, */*",
        "accept-language": "id,en-US;q=0.9,en;q=0.8",
        "access-control-allow-origin": "true",
        "channelid": os.getenv("FLS_CHANNEL_ID", "516"),
        "country_code": os.getenv("FLS_COUNTRY_CODE", "ID"),
        "crossorigin": "true",
        "dev_id": os.getenv("FLS_DEV_ID", "5d01d64ac5b0026957052f0330129fc6"),
        "device_type": "web",
        "ip": os.getenv("FLS_IP", "103.150.218.78"),
        "origin": "https://freelivesports.tv",
        "pubid": os.getenv("FLS_PUB_ID", "50183"),
        "referer": "https://freelivesports.tv/",
        "uid": os.getenv("FLS_UID", "7938114"),
        "user-agent": os.getenv("FLS_USER_AGENT", FLS_DEFAULT_USER_AGENT),
    }
    if token:
        headers["access-token"] = token
    return headers


def ensure_fls_token(session, force_refresh=False):
    if not force_refresh:
        env_token = (os.getenv("GIZMOTT_ACCESS_TOKEN") or "").strip()
        if env_token:
            return env_token
    return authenticate_fls_guest(session)


def fetch_fls_streams_concurrent(session, channel_ids, headers, max_workers=8, timeout=15):
    results = {}
    unique_ids = [cid for cid in dict.fromkeys(channel_ids) if cid]
    if not unique_ids:
        return results

    from concurrent.futures import ThreadPoolExecutor, as_completed

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {
            executor.submit(fetch_fls_stream_url, session, cid, headers, timeout): cid
            for cid in unique_ids
        }
        for future in as_completed(future_map):
            cid = future_map[future]
            try:
                results[cid] = future.result() or ""
            except Exception:
                results[cid] = ""
    return results

def extract_gizmott_list(payload):
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            for key in ("channels", "items", "list", "schedules", "shows"):
                val = data.get(key)
                if isinstance(val, list):
                    return [item for item in val if isinstance(item, dict)]
    return []


def fetch_fls_stream_url(session, ch_id, headers=None, timeout=15):
    if not session or not ch_id:
        return ""
    req_headers = headers if headers is not None else build_fls_headers()
    try:
        detail_res = session.get(
            f"https://api.gizmott.com/api/v1/fastchannel/details/{ch_id}",
            headers=req_headers,
            timeout=timeout,
        )
        if detail_res.status_code == 200:
            items = extract_gizmott_list(detail_res.json())
            if items:
                first = items[0]
                return clean_url_str(first.get("live_link") or first.get("stream_url") or "")
    except Exception:
        pass
    return ""


def extract_genre_from_url(url):
    if not url:
        return None
    try:
        from urllib.parse import parse_qs, urlparse

        parsed_url = urlparse(str(url).strip())
        query_params = parse_qs(parsed_url.query)
        for key in ("content_genre", "ads.content_genre", "genre", "content_cat"):
            vals = query_params.get(key)
            if vals and vals[0]:
                return clean_text_str(vals[0])
    except Exception:
        pass
    return None


def format_fls_group_name(raw_group, channel_name=""):
    text_to_check = f"{raw_group or ''} {channel_name}".strip().lower()
    if "live sports" in text_to_check:
        return "Live Sports"
    return "Sports"


def authenticate_fls_guest(session=None):
    if not session:
        session = create_robust_session()

    auth_url = "https://api.gizmott.com/api/v1/account/authenticate"
    headers = build_fls_headers()
    try:
        response = session.get(auth_url, headers=headers, timeout=15)
        if response.status_code == 200:
            return response.json().get("token")
    except Exception:
        pass
    return None


def fetch_fls_streams_concurrent(session, channel_ids, headers, max_workers=10, timeout=15):
    results = {}
    unique_ids = [cid for cid in dict.fromkeys(channel_ids) if cid]
    if not unique_ids:
        return results

    from concurrent.futures import ThreadPoolExecutor, as_completed

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {
            executor.submit(fetch_fls_stream_url, session, cid, headers, timeout): cid
            for cid in unique_ids
        }
        for future in as_completed(future_map):
            cid = future_map[future]
            try:
                results[cid] = future.result() or ""
            except Exception:
                results[cid] = ""
    return results

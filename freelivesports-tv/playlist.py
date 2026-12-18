import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(BASE_DIR, ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from utils import (
    build_fls_headers,
    clean_text_str,
    clean_url_str,
    create_robust_session,
    ensure_fls_token,
    extract_genre_from_url,
    extract_gizmott_list,
    extract_icon_from_any,
    fetch_fls_streams_concurrent,
    format_fls_group_name,
)

EXCLUDED_IDS = {"Select"}
EXCLUDED_NAMES = {"Select"}
EPG_URL = "https://sulthanpamenan.github.io/IPTV_Master/freelivesports-tv/epg.xml"
DEFAULT_OUTPUT_M3U = os.path.join(BASE_DIR, "playlist.m3u")


def _escape_m3u_attr(val) -> str:
    return clean_text_str(val).replace('"', "'")


def _sanitize_stream_url(url: str) -> str:
    cleaned = clean_url_str(url)
    if not cleaned or "\r" in cleaned or "\n" in cleaned:
        return ""
    return cleaned


def _collect_candidates(session, headers):
    candidates = []
    seen_ids = set()
    auth_failed_code = None

    def _add_item(ch, default_group="Sports"):
        if not isinstance(ch, dict):
            return
        ch_id = str(ch.get("channel_id") or ch.get("id") or "").strip()
        if not ch_id or ch_id in EXCLUDED_IDS or ch_id in seen_ids:
            return

        name = clean_text_str(
            ch.get("show_name") or ch.get("channel_name") or ch.get("name") or "Unknown"
        )
        if not name or name in EXCLUDED_NAMES:
            return

        seen_ids.add(ch_id)
        candidates.append(
            {
                "id": ch_id,
                "name": name,
                "logo": extract_icon_from_any(
                    ch.get("logo_thumb")
                    or ch.get("hero_image")
                    or ch.get("logo")
                    or ch.get("icon")
                ),
                "raw_group": ch.get("category_name") or ch.get("genre") or default_group,
            }
        )

    try:
        res = session.get(
            "https://api.gizmott.com/api/v1/fastchannel/list",
            headers=headers,
            timeout=15,
        )
        if res.status_code in (401, 403):
            auth_failed_code = res.status_code
        elif res.status_code == 200:
            for ch in extract_gizmott_list(res.json()):
                _add_item(ch, default_group="Sports")
    except Exception as e:
        print(f"Error retrieving master list: {e}")

    try:
        response = session.get(
            "https://api.gizmott.com/api/v2/home",
            headers=headers,
            timeout=15,
        )
        if response.status_code in (401, 403):
            auth_failed_code = response.status_code
        elif response.status_code == 200:
            home_data = response.json().get("data", [])
            if isinstance(home_data, list):
                for section in home_data:
                    if not isinstance(section, dict):
                        continue
                    default_group = section.get("category_name") or "Sports"
                    shows = section.get("shows") or section.get("channels") or []
                    if isinstance(shows, list):
                        for ch in shows:
                            _add_item(ch, default_group=default_group)
    except Exception as e:
        print(f"Error fetching home data: {e}")

    return candidates, (auth_failed_code or 200)


def _write_m3u_atomic(output_path: str, content: str) -> None:
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    tmp_path = f"{output_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.replace(tmp_path, output_path)


def generate_playlist(output_path=DEFAULT_OUTPUT_M3U):
    session = create_robust_session()
    token = ensure_fls_token(session, force_refresh=False)
    if not token:
        print("Cannot proceed with playlist creation because the token could not be obtained.")
        return

    headers = build_fls_headers(token)
    candidates, status_code = _collect_candidates(session, headers)
    if status_code in (401, 403):
        token = ensure_fls_token(session, force_refresh=True)
        if not token:
            print("Cannot proceed with playlist creation after token refresh failed.")
            return
        headers = build_fls_headers(token)
        candidates, _ = _collect_candidates(session, headers)

    stream_map = fetch_fls_streams_concurrent(
        session,
        [c["id"] for c in candidates],
        headers=headers,
        max_workers=20,
        timeout=15,
    )

    m3u_lines = [f'#EXTM3U url-tvg="{EPG_URL}"']

    channel_count = 0
    for ch in candidates:
        stream_url = _sanitize_stream_url(stream_map.get(ch["id"], ""))
        if not stream_url:
            continue

        genre_from_url = extract_genre_from_url(stream_url)
        group_name = format_fls_group_name(genre_from_url or ch["raw_group"], ch["name"])

        tvg_id = _escape_m3u_attr(ch["id"])
        tvg_name = _escape_m3u_attr(ch["name"])
        tvg_logo = _escape_m3u_attr(ch["logo"])
        grp_attr = _escape_m3u_attr(group_name)
        title_clean = clean_text_str(ch["name"])

        m3u_lines.append(
            f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-name="{tvg_name}" tvg-logo="{tvg_logo}" group-title="{grp_attr}",{title_clean}'
        )
        m3u_lines.append(stream_url)
        channel_count += 1

    _write_m3u_atomic(output_path, "\n".join(m3u_lines) + "\n")
    print(f"FLS Playlist successfully generated with {channel_count} channels.")


if __name__ == "__main__":
    generate_playlist()

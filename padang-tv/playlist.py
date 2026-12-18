import os
import sys
import streamlink

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(BASE_DIR, ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from utils import DEFAULT_USER_AGENT

EPG_URL = "https://sulthanpamenan.github.io/IPTV_Master/padang-tv/epg.xml"
LOGO_URL = "https://padangtv.id/wp-content/uploads/2020/07/logo1-e1595189708614.png"
TWITCH_CHANNEL_URL = "https://www.twitch.tv/padang_tv"
OUTPUT_M3U = os.path.join(BASE_DIR, "playlist.m3u")


def get_stream_url(channel_url: str) -> str | None:
    try:
        print("[*] Extracting stream URL via Streamlink...")
        streams = streamlink.streams(channel_url)
        if not streams:
            return None
        stream = streams.get("best")
        url = (getattr(stream, "url", None) or "").strip()
        if url.startswith(("http://", "https://")) and "\n" not in url and "\r" not in url:
            return url
    except Exception as exc:
        print(f"[!] Streamlink Exception: {exc}")
    return None


def build_m3u(stream_url: str | None) -> str:
    header = f'#EXTM3U url-tvg="{EPG_URL}"'
    if not stream_url:
        return f"{header}\n"

    ua = DEFAULT_USER_AGENT.replace("\r", "").replace("\n", "").strip()
    headers = f"User-Agent={ua}&Referer=https://player.twitch.tv/"
    lines = [
        header,
        f'#EXTINF:-1 tvg-id="PadangTV.id" tvg-name="Padang TV" tvg-logo="{LOGO_URL}" group-title="Local",Padang TV',
        "#KODIPROP:inputstreamaddon=inputstream.adaptive",
        "#KODIPROP:inputstream.adaptive.manifest_type=hls",
        f"#KODIPROP:inputstream.adaptive.stream_headers={headers}",
        stream_url,
    ]
    return "\n".join(lines) + "\n"


def write_m3u_atomic(content: str) -> None:
    tmp_path = f"{OUTPUT_M3U}.tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.replace(tmp_path, OUTPUT_M3U)


def main() -> None:
    stream_url = get_stream_url(TWITCH_CHANNEL_URL)
    content = build_m3u(stream_url)
    write_m3u_atomic(content)

    if not stream_url:
        print(f"[X] Stream offline. Cleared channels in {OUTPUT_M3U} (kept EPG header).")
    else:
        print(f"[SUCCESS] Updated {OUTPUT_M3U} successfully.")


if __name__ == "__main__":
    main()

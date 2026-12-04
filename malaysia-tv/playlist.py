import sys
from channels import CHANNELS
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

DEFAULT_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def build_m3u(proxy_base_url: str = "http://127.0.0.1:5001") -> str:
    proxy_base = proxy_base_url.rstrip("/")
    headers_suffix = f"|User-Agent={DEFAULT_UA}&Referer=https://malaysia-tv.net/&Origin=https://malaysia-tv.net"
    lines = ["#EXTM3U"]

    for ch in CHANNELS:
        ch_name = ch["name"]
        attrs = [
            f'tvg-id="{ch["tvg_id"]}" tvg-name="{ch_name}" tvg-logo="{ch["logo"]}" group-title="{ch["group"]}"',
        ]
        if ch.get("type") == "radio":
            attrs.append('radio="true"')

        lines.append(f'#EXTINF:-1 {" ".join(attrs)},{ch_name}')
        if ch.get("type") == "radio":
            lines.append(f"{proxy_base}/live?ch={ch_name.replace(' ', '%20')}")
        else:
            lines.append('#KODIPROP:inputstream=inputstream.ffmpegdirect')
            lines.append('#KODIPROP:inputstream.ffmpegdirect.is_realtime_stream=true')
            lines.append(
                f"{proxy_base}/live?ch={ch_name.replace(' ', '%20')}{headers_suffix}"
            )

    return "\n".join(lines) + "\n"


def main():
    out_file = Path(__file__).resolve().parent / "playlist.m3u"
    out_file.write_text(build_m3u(), encoding="utf-8")
    print(f"[OK] {out_file} created ({len(CHANNELS)} channel).")


if __name__ == "__main__":
    main()

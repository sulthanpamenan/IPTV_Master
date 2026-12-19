import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
for p in (str(ROOT_DIR), str(BASE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from utils import DEFAULT_USER_AGENT, clean_url_str, create_robust_session, save_json_cache

CHANNELS = {
    "trans7": {"url": "https://20.detik.com/live/trans-7", "referer": "https://20.detik.com/"},
    "transtv": {"url": "https://20.detik.com/live/trans-tv", "referer": "https://20.detik.com/"},
    "cnntv": {"url": "https://20.detik.com/live/cnn-tv", "referer": "https://www.cnnindonesia.com/"},
    "cnbctv": {"url": "https://20.detik.com/live/cnbc-tv", "referer": "https://www.cnbcindonesia.com/"},
}

GIST_ID = (os.environ.get("GIST_ID") or "").strip()
GITHUB_TOKEN = (os.environ.get("GITHUB_TOKEN") or "").strip()
GIST_FILENAME = (os.environ.get("GIST_FILENAME") or "transmedia.json").strip()
GIST_API_URL = f"https://api.github.com/gists/{GIST_ID}" if (GIST_ID and GITHUB_TOKEN) else ""

HTTP = create_robust_session(
    {
        "Authorization": f"Bearer {GITHUB_TOKEN}" if GITHUB_TOKEN else "",
        "Accept": "application/vnd.github+json",
        "User-Agent": DEFAULT_USER_AGENT,
    }
)


def _is_valid_stream_m3u8(url: str) -> bool:
    cleaned = clean_url_str(url)
    low = cleaned.lower()
    if ".m3u8" not in low or any(bad in low for bad in ("ads", "advert", "preroll", "midroll")):
        return False
    return "wowzatoken" in low or any(
        host in low for host in ("video.detik.com", "live.cnnindonesia.com", "live.cnbcindonesia.com")
    )


def fetch_single_channel(browser, channel_key: str, cfg: dict):
    page_url = cfg["url"]
    referer = cfg.get("referer", "https://20.detik.com/")
    m3u8_url = None
    cookies_dict = {}
    context = None

    try:
        context = browser.new_context(
            user_agent=DEFAULT_USER_AGENT,
            viewport={"width": 1280, "height": 720},
            extra_http_headers={"Referer": referer},
        )
        page = context.new_page()

        def handle_request(req):
            nonlocal m3u8_url
            if not m3u8_url and _is_valid_stream_m3u8(req.url):
                m3u8_url = req.url

        page.on("request", handle_request)
        page.goto(page_url, timeout=45000, wait_until="domcontentloaded")
        time.sleep(3)

        targets = ["video", ".vjs-big-play-button", "#player", ".video-js"]
        for target in targets:
            try:
                if page.is_visible(target):
                    page.click(target, timeout=1500)
            except Exception:
                pass

        for frame in page.frames:
            for target in [*targets, "button"]:
                try:
                    loc = frame.locator(target).first
                    if loc.is_visible(timeout=1000):
                        loc.click(timeout=1500)
                except Exception:
                    pass

        page.mouse.click(640, 360)
        for _ in range(40):
            if m3u8_url:
                break
            time.sleep(0.5)

        for c in context.cookies():
            cookies_dict[c["name"]] = c["value"]
    except Exception as e:
        print(f"[!] Error fetching {channel_key}: {e}")
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:
                pass

    return m3u8_url, cookies_dict


def get_token_with_retry(browser, channel_key: str, cfg: dict, max_retries: int = 3):
    for _ in range(max_retries):
        token, cookies = fetch_single_channel(browser, channel_key, cfg)
        if token:
            return token, cookies
        time.sleep(3)
    return None, {}


def load_gist_tokens() -> dict:
    if not GIST_API_URL:
        return {}
    try:
        res = HTTP.get(GIST_API_URL, timeout=10)
        if res.status_code == 200:
            content = res.json().get("files", {}).get(GIST_FILENAME, {}).get("content", "{}")
            data = json.loads(content)
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def save_gist_tokens(tokens: dict) -> None:
    if not GIST_API_URL:
        return
    payload = {"files": {GIST_FILENAME: {"content": json.dumps(tokens, indent=2, ensure_ascii=False)}}}
    res = HTTP.patch(GIST_API_URL, json=payload, timeout=15)
    res.raise_for_status()


if __name__ == "__main__":
    if not GIST_API_URL:
        print("[!] GIST_ID or GITHUB_TOKEN is missing; skipping Gist update.")
        raise SystemExit(0)

    current_tokens = load_gist_tokens()
    updated = False

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-setuid-sandbox", "--autoplay-policy=no-user-gesture-required"],
        )
        try:
            for channel, cfg in CHANNELS.items():
                token, cookies = get_token_with_retry(browser, channel, cfg)
                if token:
                    current_tokens[channel] = {"url": token, "cookies": cookies}
                    updated = True
                time.sleep(3)
        finally:
            browser.close()

    if updated:
        try:
            save_gist_tokens(current_tokens)
            save_json_cache(str(BASE_DIR / "transmedia.json"), current_tokens)
        except Exception as e:
            print(f"[!] Failed to save tokens to Gist: {e}")

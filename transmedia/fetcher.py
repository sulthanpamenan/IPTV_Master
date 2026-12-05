import json
import os
import time
import requests
from playwright.sync_api import sync_playwright

CHANNELS = {
    "trans7": {
        "url": "https://20.detik.com/live/trans-7",
        "referer": "https://20.detik.com/",
    },
    "transtv": {
        "url": "https://20.detik.com/live/trans-tv",
        "referer": "https://20.detik.com/",
    },
    "cnntv": {
        "url": "https://20.detik.com/live/cnn-tv",
        "referer": "https://www.cnnindonesia.com/",
    },
    "cnbctv": {
        "url": "https://20.detik.com/live/cnbc-tv",
        "referer": "https://www.cnbcindonesia.com/",
    },
}

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
GIST_ID = os.environ.get("GIST_ID")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN")
GIST_FILENAME = os.environ.get("GIST_FILENAME", "transmedia.json")
GIST_API_URL = f"https://api.github.com/gists/{GIST_ID}"


def fetch_single_channel(channel_key, cfg):
    page_url = cfg["url"]
    referer = cfg.get("referer", "https://20.detik.com/")
    m3u8_url = None
    cookies_dict = {}

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--autoplay-policy=no-user-gesture-required",
                ],
            )
            context = browser.new_context(
                user_agent=USER_AGENT,
                viewport={"width": 1280, "height": 720},
                extra_http_headers={"Referer": referer},
            )
            page = context.new_page()

            def handle_request(req):
                nonlocal m3u8_url
                url = req.url
                if ".m3u8" in url:
                    if "ads" not in url.lower() and "advert" not in url.lower():
                        if "wowzatoken" in url or any(
                            host in url for host in ("video.detik.com", "live.cnnindonesia.com", "live.cnbcindonesia.com")
                        ):
                            m3u8_url = url

            page.on("request", handle_request)
            page.goto(page_url, timeout=45000, wait_until="domcontentloaded")
            time.sleep(3)

            for target in ["video", ".vjs-big-play-button", "#player", ".video-js"]:
                try:
                    if page.is_visible(target):
                        page.click(target, timeout=1500)
                except Exception:
                    pass

            for frame in page.frames:
                for target in ["video", ".vjs-big-play-button", "#player", ".video-js", "button"]:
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

            browser.close()
    except Exception as e:
        print(f"[!] Error fetching {channel_key}: {e}")

    return m3u8_url, cookies_dict


def get_token_with_retry(channel_key, cfg, max_retries=3):
    for attempt in range(1, max_retries + 1):
        token, cookies = fetch_single_channel(channel_key, cfg)
        if token:
            return token, cookies
        time.sleep(3)
    return None, {}


def load_gist_tokens():
    try:
        headers = {
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github.v3+json"
        }
        res = requests.get(GIST_API_URL, headers=headers, timeout=10)
        if res.status_code == 200:
            files = res.json().get("files", {})
            file_data = files.get(GIST_FILENAME, {})
            content = file_data.get("content", "{}")
            return json.loads(content)
    except Exception:
        pass
    return {}


def save_gist_tokens(tokens):
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github.v3+json",
        "Content-Type": "application/json"
    }
    payload = {
        "files": {
            GIST_FILENAME: {
                "content": json.dumps(tokens, indent=4)
            }
        }
    }
    res = requests.patch(GIST_API_URL, headers=headers, json=payload, timeout=10)
    res.raise_for_status()


if __name__ == "__main__":
    current_tokens = load_gist_tokens()
    updated = False

    for channel, cfg in CHANNELS.items():
        token, cookies = get_token_with_retry(channel, cfg)
        if token:
            current_tokens[channel] = {
                "url": token,
                "cookies": cookies
            }
            updated = True
        time.sleep(3)

    if updated:
        try:
            save_gist_tokens(current_tokens)
            with open("transmedia.json", "w", encoding="utf-8") as f:
                json.dump(current_tokens, f, indent=4)
        except Exception as e:
            print(f"[!] Failed to save tokens to Gist: {e}")

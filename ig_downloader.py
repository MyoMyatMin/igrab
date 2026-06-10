"""
ig_downloader.py — Core download logic (importable module)
Called by both app.py (web UI) and can still be run directly.
"""

import sys
import re
import os
import time
import random
import threading
from datetime import datetime, timezone
from pathlib import Path

try:
    import requests
except ImportError:
    requests = None

try:
    import browser_cookie3
except ImportError:
    browser_cookie3 = None

# ─────────────────────────────────────────────
#  CONSTANTS
# ─────────────────────────────────────────────

BROWSER_MAP_NAMES = ["brave", "chrome", "firefox", "edge", "safari", "chromium", "opera"]

BASE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "X-IG-App-ID":     "936619743392459",
    "X-ASBD-ID":       "129477",
    "Accept":          "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer":         "https://www.instagram.com/",
    "Origin":          "https://www.instagram.com",
    "Sec-Fetch-Site":  "same-origin",
    "Sec-Fetch-Mode":  "cors",
    "Sec-Fetch-Dest":  "empty",
}

# ─────────────────────────────────────────────
#  SESSION
# ─────────────────────────────────────────────

def build_session(browser: str) -> requests.Session:
    if browser_cookie3 is None:
        raise RuntimeError("browser_cookie3 is not installed.")

    browser_fns = {
        "brave":    browser_cookie3.brave,
        "chrome":   browser_cookie3.chrome,
        "firefox":  browser_cookie3.firefox,
        "edge":     browser_cookie3.edge,
        "safari":   browser_cookie3.safari,
        "chromium": browser_cookie3.chromium,
        "opera":    browser_cookie3.opera,
    }
    b = browser.lower()
    if b not in browser_fns:
        raise ValueError(f"Unknown browser '{browser}'. Options: {list(browser_fns.keys())}")

    try:
        cookiejar = browser_fns[b](domain_name=".instagram.com")
    except Exception as e:
        raise RuntimeError(
            f"Failed to read cookies from {b}: {e}\n"
            "macOS: grant Terminal Full Disk Access in System Settings → Privacy & Security."
        )

    session = requests.Session()
    session.cookies.update(cookiejar)
    session.headers.update(BASE_HEADERS)

    csrf = (session.cookies.get("csrftoken", domain=".instagram.com") or
            session.cookies.get("csrftoken"))
    if csrf:
        session.headers["X-CSRFToken"] = csrf

    sessionid = (session.cookies.get("sessionid", domain=".instagram.com") or
                 session.cookies.get("sessionid"))
    if not sessionid:
        raise RuntimeError(
            "No 'sessionid' cookie found. "
            "Make sure you are logged into Instagram in your browser."
        )
    return session

# ─────────────────────────────────────────────
#  PROFILE INFO
# ─────────────────────────────────────────────

def get_user_info(session: requests.Session, username: str, emit=None) -> dict:
    def log(msg): emit("info", msg) if emit else None

    # Method 1: JSON API (single attempt — rate-limited sessions fall through immediately)
    api_url = f"https://www.instagram.com/api/v1/users/web_profile_info/?username={username}"
    resp = session.get(api_url, timeout=30)
    if resp.status_code == 200:
        data = resp.json()
        user = data.get("data", {}).get("user")
        if user:
            return {
                "id":                 user["id"],
                "username":           user["username"],
                "is_private":         user.get("is_private", False),
                "followed_by_viewer": user.get("followed_by_viewer", False),
                "media_count":        user.get("edge_owner_to_timeline_media", {}).get("count", "?"),
                "via_scrape":         False,
            }
    if resp.status_code == 404:
        raise ValueError(f"Profile @{username} not found.")
    if resp.status_code in (401, 403):
        raise PermissionError("Not authenticated. Re-login to Instagram in your browser.")
    if resp.status_code == 429:
        log("API rate-limited — switching to HTML scrape immediately...")
    else:
        log(f"API returned {resp.status_code} — switching to HTML scrape...")

    # Method 2: HTML scrape fallback
    log("Falling back to profile page scrape...")
    html_url = f"https://www.instagram.com/{username}/"
    resp = session.get(html_url, timeout=30, headers={
        **BASE_HEADERS,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
    })
    if resp.status_code == 429:
        wait = int(resp.headers.get("Retry-After", 300))
        log(f"Still rate limited. Waiting {wait}s...")
        for remaining in range(wait, 0, -10):
            if remaining % 60 == 0 or remaining <= 10:
                log(f"  Retrying in {remaining}s...")
            time.sleep(min(10, remaining))
        resp = session.get(html_url, timeout=30)
    if not resp.ok:
        raise ConnectionError(f"Could not load profile page: {resp.status_code}")

    html = resp.text
    user_id = None
    for pat in [
        r'"user_id"\s*:\s*"(\d+)"',
        r'"id"\s*:\s*"(\d+)".*?"username"\s*:\s*"' + re.escape(username) + '"',
        r'profilePage_(\d+)',
        r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"',
    ]:
        m = re.search(pat, html)
        if m:
            user_id = m.group(1)
            break

    if not user_id:
        raise ValueError(
            "Could not extract user ID from profile page. "
            "Are you logged into Instagram in your browser?"
        )

    is_private         = bool(re.search(r'"is_private"\s*:\s*true', html))
    followed_by_viewer = bool(re.search(r'"followed_by_viewer"\s*:\s*true', html))
    count_m = re.search(r'"edge_owner_to_timeline_media"\s*:\s*\{"count"\s*:\s*(\d+)', html)

    return {
        "id":                 user_id,
        "username":           username,
        "is_private":         is_private,
        "followed_by_viewer": followed_by_viewer,
        "media_count":        int(count_m.group(1)) if count_m else "?",
        "via_scrape":         True,
    }

# ─────────────────────────────────────────────
#  FEED ITERATOR
# ─────────────────────────────────────────────

def iter_posts(session: requests.Session, user_id: str):
    url = f"https://www.instagram.com/api/v1/feed/user/{user_id}/"
    params = {"count": 12}
    while True:
        resp = session.get(url, params=params, timeout=30)
        if resp.status_code == 429:
            time.sleep(300)
            continue
        if not resp.ok:
            break
        data = resp.json()
        for item in data.get("items", []):
            yield item
        if not data.get("more_available"):
            break
        params["max_id"] = data.get("next_max_id")
        time.sleep(random.uniform(4.0, 8.0))

# ─────────────────────────────────────────────
#  IMAGE URL EXTRACTION
# ─────────────────────────────────────────────

def extract_image_urls(post: dict) -> list:
    urls = []
    carousel = post.get("carousel_media")
    if carousel:
        for item in carousel:
            if item.get("media_type") == 2:
                continue
            candidates = item.get("image_versions2", {}).get("candidates", [])
            if candidates:
                urls.append(candidates[0]["url"])
        return urls
    if post.get("media_type") == 2:
        return []
    candidates = post.get("image_versions2", {}).get("candidates", [])
    if candidates:
        urls.append(candidates[0]["url"])
    return urls

# ─────────────────────────────────────────────
#  MAIN DOWNLOAD RUNNER
# ─────────────────────────────────────────────

_stop_event = threading.Event()

def stop_download():
    _stop_event.set()

def run_download(config: dict, emit):
    """
    Main entry point called by app.py.

    Args:
        config: dict with keys: target_username, browser, output_dir,
                sleep_min, sleep_max, pause_every, pause_min, pause_max
        emit:   callable(type, message) for progress events.
                type is one of: 'info', 'ok', 'skip', 'error', 'done', 'summary'
    """
    _stop_event.clear()

    target    = config["target_username"]
    browser   = config["browser"]
    out_root  = Path(config.get("output_dir", "."))
    sleep_min = float(config.get("sleep_min", 2.0))
    sleep_max = float(config.get("sleep_max", 5.0))
    pause_n   = int(config.get("pause_every", 15))
    pause_min = float(config.get("pause_min", 20.0))
    pause_max = float(config.get("pause_max", 50.0))

    try:
        emit("info", f"Loading cookies from {browser}...")
        session = build_session(browser)
        emit("ok",   "Session loaded successfully.")

        emit("info", f"Fetching profile: @{target}")
        profile = get_user_info(session, target, emit=emit)
        emit("ok",
             f"Profile: @{profile['username']} | "
             f"Posts: {profile['media_count']} | "
             f"Private: {profile['is_private']}")

        if profile["is_private"] and not profile["followed_by_viewer"]:
            if profile["via_scrape"]:
                emit("info", "Account is private — attempting feed (follow status unverified).")
            else:
                emit("error", f"@{target} is private and does not follow you back.")
                return

        out_dir = out_root / profile["username"]
        out_dir.mkdir(parents=True, exist_ok=True)
        emit("info", f"Saving to: {out_dir.resolve()}")

        downloaded = skipped_video = skipped_existing = errors = post_n = 0

        for post in iter_posts(session, profile["id"]):
            if _stop_event.is_set():
                emit("info", "Download stopped by user.")
                break

            post_n += 1
            shortcode = post.get("code", post.get("pk", f"post{post_n}"))
            taken_at  = post.get("taken_at", 0)
            date_str  = (datetime.fromtimestamp(taken_at, tz=timezone.utc).strftime("%Y-%m-%d")
                         if taken_at else "0000-00-00")

            img_urls = extract_image_urls(post)
            if not img_urls:
                skipped_video += 1
                emit("skip", f"[{post_n:>4}] ⏭  Skipping video: {shortcode}")
                continue

            for idx, url in enumerate(img_urls):
                suffix   = f"_{idx+1}" if len(img_urls) > 1 else ""
                filename = f"{date_str}_{shortcode}{suffix}.jpg"
                dest     = out_dir / filename

                if dest.exists():
                    skipped_existing += 1
                    emit("skip", f"[{post_n:>4}] ✓  Already exists: {filename}")
                    continue

                try:
                    r = requests.get(url, timeout=60, stream=True)
                    r.raise_for_status()
                    with open(dest, "wb") as f:
                        for chunk in r.iter_content(8192):
                            f.write(chunk)
                    downloaded += 1
                    emit("ok", f"[{post_n:>4}] ↓  {filename}")
                except Exception as e:
                    errors += 1
                    emit("error", f"[{post_n:>4}] ✗  {filename}: {e}")

            # Rate limiting
            if post_n % pause_n == 0:
                pause = random.uniform(pause_min, pause_max)
                emit("info", f"Milestone pause ({pause_n} posts): sleeping {pause:.0f}s...")
                time.sleep(pause)
            else:
                time.sleep(random.uniform(sleep_min, sleep_max))

        emit("summary", {
            "downloaded":       downloaded,
            "skipped_existing": skipped_existing,
            "skipped_video":    skipped_video,
            "errors":           errors,
            "output_dir":       str(out_dir.resolve()),
        })
        emit("done", "Finished.")

    except Exception as e:
        emit("error", str(e))
        emit("done",  "Stopped due to error.")

"""
Instagram Private Account Photo Downloader
===========================================
Bypasses Instaloader's broken GraphQL layer entirely.
Uses Instagram's internal web API endpoints directly with browser cookies.

Requirements: pip install -r requirements.txt
Usage:
    1. Log in to Instagram in your browser.
    2. Set TARGET_USERNAME (and optionally BROWSER) below.
    3. python download_ig_private.py
"""

import sys
import os
import time
import random
import json
import re
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

try:
    import requests
except ImportError:
    print("[✗] requests not installed. Run: pip install requests")
    sys.exit(1)

try:
    import browser_cookie3
except ImportError:
    print("[✗] browser_cookie3 not installed. Run: pip install browser-cookie3")
    sys.exit(1)

# ─────────────────────────────────────────────
#  USER CONFIGURATION
# ─────────────────────────────────────────────

TARGET_USERNAME = "someones.username"

# Browser to pull session cookies from.
# Options: "brave", "chrome", "firefox", "edge", "safari", "chromium", "opera"
BROWSER = "brave"

# Folder where photos will be saved (a subfolder named after the target is created).
OUTPUT_DIR = Path(".")

# ─────────────────────────────────────────────
#  RATE LIMITING
# ─────────────────────────────────────────────

SLEEP_MIN = 2.0    # seconds between image downloads
SLEEP_MAX = 5.0

PAUSE_EVERY = 15   # extra long pause every N posts
PAUSE_MIN   = 20.0
PAUSE_MAX   = 50.0

# ─────────────────────────────────────────────
#  SESSION SETUP
# ─────────────────────────────────────────────

BROWSER_MAP = {
    "brave":    browser_cookie3.brave,
    "chrome":   browser_cookie3.chrome,
    "firefox":  browser_cookie3.firefox,
    "edge":     browser_cookie3.edge,
    "safari":   browser_cookie3.safari,
    "chromium": browser_cookie3.chromium,
    "opera":    browser_cookie3.opera,
}

# Instagram requires these headers to accept API calls from a "browser".
BASE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "X-IG-App-ID":    "936619743392459",
    "X-ASBD-ID":      "129477",
    "Accept":         "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer":        "https://www.instagram.com/",
    "Origin":         "https://www.instagram.com",
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Dest": "empty",
}


def build_session(browser: str) -> requests.Session:
    """Create a requests Session loaded with Instagram cookies from the browser."""
    b = browser.lower()
    if b not in BROWSER_MAP:
        print(f"[✗] Unknown browser '{browser}'. Options: {list(BROWSER_MAP.keys())}")
        sys.exit(1)

    print(f"[*] Loading Instagram cookies from {b}...")
    try:
        cookiejar = BROWSER_MAP[b](domain_name=".instagram.com")
    except Exception as e:
        print(f"[✗] Failed to read browser cookies: {e}")
        print("    macOS: grant Terminal Full Disk Access in System Settings → Privacy & Security.")
        sys.exit(1)

    session = requests.Session()
    session.cookies.update(cookiejar)
    session.headers.update(BASE_HEADERS)

    # Inject the CSRF token header from the cookies (Instagram requires this).
    csrf = session.cookies.get("csrftoken", domain=".instagram.com") or \
           session.cookies.get("csrftoken")
    if csrf:
        session.headers["X-CSRFToken"] = csrf

    # Verify we actually have a session.
    sessionid = session.cookies.get("sessionid", domain=".instagram.com") or \
                session.cookies.get("sessionid")
    if not sessionid:
        print("[✗] No 'sessionid' cookie found. Are you logged in to Instagram in your browser?")
        sys.exit(1)

    print(f"[✓] Session loaded (sessionid present).")
    return session


# ─────────────────────────────────────────────
#  INSTAGRAM API CALLS
# ─────────────────────────────────────────────

def get_user_info(session: requests.Session, username: str) -> dict:
    """
    Fetch basic profile info. Tries the JSON API first; falls back to
    scraping the profile HTML page. Retries automatically on 429.
    Returns a dict with keys: id, username, is_private, followed_by_viewer, media_count.
    """
    # ── Method 1: JSON API ───────────────────────────────────────────────
    api_url = f"https://www.instagram.com/api/v1/users/web_profile_info/?username={username}"
    for attempt in range(1, 4):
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
                }
        if resp.status_code == 404:
            print(f"[✗] Profile @{username} not found.")
            sys.exit(1)
        if resp.status_code in (401, 403):
            print("[✗] Not authenticated. Re-login to Instagram in your browser.")
            sys.exit(1)
        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", 60 * attempt))
            print(f"  [!] Rate limited (429). Waiting {retry_after}s (attempt {attempt}/3)...")
            time.sleep(retry_after)
            continue
        print(f"  [!] API returned {resp.status_code}, trying HTML fallback...")
        break

    # ── Method 2: HTML page scrape ───────────────────────────────────────
    print(f"[*] Falling back to profile page HTML scrape for @{username}...")
    html_url = f"https://www.instagram.com/{username}/"
    resp = session.get(html_url, timeout=30, headers={
        **BASE_HEADERS,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
    })

    if resp.status_code == 429:
        wait = int(resp.headers.get("Retry-After", 300))
        print(f"  [!] Still rate limited. Waiting {wait}s then retrying once more...")
        time.sleep(wait)
        resp = session.get(html_url, timeout=30)

    if not resp.ok:
        print(f"[✗] Could not load profile page: {resp.status_code}")
        sys.exit(1)

    html = resp.text

    # Instagram embeds profile data as JSON inside <script> tags.
    # Try several known patterns across different Instagram versions.
    patterns = [
        r'"user_id"\s*:\s*"(\d+)"',
        r'"id"\s*:\s*"(\d+)".*?"username"\s*:\s*"' + re.escape(username) + '"',
        r'profilePage_(\d+)',
        r'"owner"\s*:\s*\{[^}]*"id"\s*:\s*"(\d+)"',
    ]
    user_id = None
    for pat in patterns:
        m = re.search(pat, html)
        if m:
            user_id = m.group(1)
            break

    if not user_id:
        print("[✗] Could not extract user ID from profile page.")
        print("    Instagram may have changed its page format, or you are not logged in.")
        print("    Try opening Instagram in Brave, refreshing your login, and re-running.")
        sys.exit(1)

    # Extract privacy and follow status from the HTML blob.
    is_private         = bool(re.search(r'"is_private"\s*:\s*true', html))
    followed_by_viewer = bool(re.search(r'"followed_by_viewer"\s*:\s*true', html))
    count_m = re.search(r'"edge_owner_to_timeline_media"\s*:\s*\{"count"\s*:\s*(\d+)', html)
    media_count = int(count_m.group(1)) if count_m else "?"

    print(f"[✓] Extracted profile via HTML scrape (id={user_id}).")
    return {
        "id":                 user_id,
        "username":           username,
        "is_private":         is_private,
        # NOTE: followed_by_viewer is unreliable from HTML scrape;
        # the feed API will reject us naturally if we truly lack access.
        "followed_by_viewer": followed_by_viewer,
        "media_count":        media_count,
        "via_scrape":         True,   # signals that follow status may be wrong
    }


def iter_posts(session: requests.Session, user_id: str):
    """
    Generator that yields individual post dicts from the user's feed,
    handling pagination automatically.

    Uses the /api/v1/feed/user/{id}/ endpoint (stable; not GraphQL).
    """
    url = f"https://www.instagram.com/api/v1/feed/user/{user_id}/"
    params = {"count": 12}
    page = 0

    while True:
        page += 1
        resp = session.get(url, params=params, timeout=30)

        if resp.status_code == 429:
            wait = 300
            print(f"\n  [!] Rate limited (429). Pausing {wait}s before retrying...")
            time.sleep(wait)
            continue

        if not resp.ok:
            print(f"\n  [!] Feed request failed: {resp.status_code} — stopping.")
            break

        data = resp.json()
        items = data.get("items", [])

        if not items:
            break

        for item in items:
            yield item

        if not data.get("more_available"):
            break

        # Move to the next page.
        params["max_id"] = data.get("next_max_id")

        # Polite pause between pages.
        time.sleep(random.uniform(SLEEP_MIN * 2, SLEEP_MAX * 2))


def extract_image_urls(post: dict) -> list[str]:
    """
    Extract the highest-resolution image URL(s) from a post dict.
    Handles single images, carousels (sidecars), and skips videos.
    """
    urls = []

    # Carousel / sidecar post — multiple images.
    carousel = post.get("carousel_media")
    if carousel:
        for item in carousel:
            if item.get("media_type") == 2:
                # video slide — skip
                continue
            img_versions = item.get("image_versions2", {}).get("candidates", [])
            if img_versions:
                # Candidates are sorted largest→smallest; take the first.
                urls.append(img_versions[0]["url"])
        return urls

    # Single video post — skip entirely.
    if post.get("media_type") == 2:
        return []

    # Single image post.
    img_versions = post.get("image_versions2", {}).get("candidates", [])
    if img_versions:
        urls.append(img_versions[0]["url"])

    return urls


def download_image(session: requests.Session, url: str, dest: Path) -> bool:
    """Download a single image URL to dest. Returns True on success."""
    try:
        # Use a clean session without Instagram API headers for the CDN request.
        resp = requests.get(url, timeout=60, stream=True)
        resp.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                f.write(chunk)
        return True
    except Exception as e:
        print(f" [✗] Download error: {e}")
        return False


# ─────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────

def main():
    print("=" * 52)
    print("  Instagram Private Account Photo Downloader")
    print("=" * 52)

    # ── 1. Build authenticated session ──────────────────────────────────
    session = build_session(BROWSER)

    # ── 2. Fetch target profile info ────────────────────────────────────
    print(f"[*] Fetching profile: @{TARGET_USERNAME}")
    profile = get_user_info(session, TARGET_USERNAME)

    print(f"[✓] Profile: @{profile['username']} | "
          f"Posts: {profile['media_count']} | "
          f"Private: {profile['is_private']} | "
          f"Follows you: {profile['followed_by_viewer']}")

    if profile["is_private"] and not profile["followed_by_viewer"]:
        if profile.get("via_scrape"):
            # HTML scrape can't reliably detect follow status — proceed and let
            # the feed API return an error if we genuinely lack access.
            print(f"[~] @{TARGET_USERNAME} appears private; attempting feed anyway "
                  f"(follow status could not be verified from HTML).")
        else:
            print(f"[✗] @{TARGET_USERNAME} is private and does not follow you back.")
            print("    You must mutually follow each other to download their posts.")
            sys.exit(1)

    # ── 3. Prepare output directory ─────────────────────────────────────
    out_dir = OUTPUT_DIR / profile["username"]
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[*] Saving images to: {out_dir.resolve()}\n")

    # ── 4. Iterate posts and download images ────────────────────────────
    downloaded = skipped_video = skipped_existing = errors = post_n = 0

    for post in iter_posts(session, profile["id"]):
        post_n += 1
        shortcode = post.get("code", post.get("pk", f"post{post_n}"))

        # Derive a date string from the post timestamp.
        taken_at = post.get("taken_at", 0)
        date_str = datetime.fromtimestamp(taken_at, tz=timezone.utc).strftime("%Y-%m-%d") if taken_at else "0000-00-00"

        # Extract image URLs (empty list = video, skip).
        img_urls = extract_image_urls(post)

        if not img_urls:
            skipped_video += 1
            print(f"  [{post_n:>4}] ⏭  Skipping video: {shortcode}")
            continue

        # Download each image in the post (carousels may have multiple).
        for idx, url in enumerate(img_urls):
            suffix = f"_{idx+1}" if len(img_urls) > 1 else ""
            filename = f"{date_str}_{shortcode}{suffix}.jpg"
            dest = out_dir / filename

            # Resume: skip if file already exists.
            if dest.exists():
                skipped_existing += 1
                print(f"  [{post_n:>4}] ✓  Already exists: {filename}")
                continue

            print(f"  [{post_n:>4}] ↓  {filename}", end="", flush=True)
            ok = download_image(session, url, dest)
            if ok:
                downloaded += 1
                print(" — done")
            else:
                errors += 1

        # ── Rate limiting ─────────────────────────────────────────────
        if post_n % PAUSE_EVERY == 0:
            pause = random.uniform(PAUSE_MIN, PAUSE_MAX)
            print(f"\n  [~] Milestone pause ({PAUSE_EVERY} posts): sleeping {pause:.0f}s...\n")
            time.sleep(pause)
        else:
            time.sleep(random.uniform(SLEEP_MIN, SLEEP_MAX))

    # ── 5. Summary ───────────────────────────────────────────────────────
    print("\n" + "─" * 52)
    print(f"  Done — @{TARGET_USERNAME}")
    print(f"  ✓ Downloaded   : {downloaded}")
    print(f"  ✓ Already had  : {skipped_existing}")
    print(f"  ⏭  Skipped (vid): {skipped_video}")
    print(f"  ✗ Errors       : {errors}")
    print(f"  Saved to       : {out_dir.resolve()}")
    print("─" * 52)


if __name__ == "__main__":
    main()

# igrab

A local web app to download photos from private Instagram accounts you mutually follow.

No password. No cloud. Runs entirely on your machine.

---

## How it works

When you're logged in to Instagram on your browser, your browser stores a session cookie (`sessionid`) locally on your computer. This tool reads that cookie directly from your browser's local storage — the same way a password manager reads saved credentials — and uses it to authenticate with Instagram on your behalf.

**Your session cookie never leaves your machine.** The app runs on `localhost` (your own computer), makes requests directly from your machine to Instagram, and saves files to your local disk. No third-party server is involved at any point.

> **Use at your own risk.** Automated downloading may violate Instagram's Terms of Service. This tool is intended for personal backup of content from accounts you mutually follow.

---

## Setup

**Requirements:** Python 3.9+, logged in to Instagram in your browser.

```bash
git clone https://github.com/YOUR_USERNAME/igrab.git
cd igrab
pip install -r requirements.txt
python app.py
```

Open **http://localhost:5000** in your browser.

---

## Usage

1. Enter the target Instagram **username**
2. Select your **browser** (where you're logged in to Instagram)
3. Set a **save folder**
4. Click **Start Download**

Already-downloaded files are skipped automatically — safe to re-run anytime.

---

## Platform notes

| OS | Notes |
|---|---|
| **macOS** | May need to grant Terminal **Full Disk Access** in System Settings → Privacy & Security |
| **Windows** | Works out of the box |
| **Linux** | If cookies are empty, launch Chrome/Brave with `--password-store=basic` |

---

## License

MIT

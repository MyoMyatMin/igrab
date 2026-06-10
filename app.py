"""
app.py — Flask web UI for the Instagram private photo downloader.
Run with: python app.py
Then open: http://localhost:5000
"""

import json
import queue
import threading
from pathlib import Path
from flask import Flask, render_template, request, Response, jsonify
import ig_downloader

app = Flask(__name__)

# ─────────────────────────────────────────────
#  STATE
# ─────────────────────────────────────────────

_state = {
    "status":   "idle",   # idle | running | done | error
    "progress": [],       # list of log entries
    "summary":  None,
}
_queue  = queue.Queue()
_lock   = threading.Lock()


def _reset():
    with _lock:
        _state["status"]   = "idle"
        _state["progress"] = []
        _state["summary"]  = None
    while not _queue.empty():
        try:
            _queue.get_nowait()
        except queue.Empty:
            break


# ─────────────────────────────────────────────
#  ROUTES
# ─────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html", browsers=ig_downloader.BROWSER_MAP_NAMES)


@app.route("/start", methods=["POST"])
def start():
    if _state["status"] == "running":
        return jsonify({"error": "Already running."}), 409

    data = request.get_json()
    config = {
        "target_username": (data.get("username") or "").strip(),
        "browser":         data.get("browser", "brave"),
        "output_dir":      data.get("output_dir", str(Path.home() / "Downloads" / "ig-photos")),
        "sleep_min":       float(data.get("sleep_min", 2.0)),
        "sleep_max":       float(data.get("sleep_max", 5.0)),
        "pause_every":     int(data.get("pause_every", 15)),
        "pause_min":       float(data.get("pause_min", 20.0)),
        "pause_max":       float(data.get("pause_max", 50.0)),
    }

    if not config["target_username"]:
        return jsonify({"error": "Username is required."}), 400

    _reset()
    with _lock:
        _state["status"] = "running"

    def emit(kind, msg):
        entry = {"type": kind, "msg": msg}
        with _lock:
            _state["progress"].append(entry)
            if kind == "summary":
                _state["summary"] = msg
            if kind == "done":
                _state["status"] = "done" if msg == "Finished." else "error"
        _queue.put(entry)

    thread = threading.Thread(target=ig_downloader.run_download,
                              args=(config, emit), daemon=True)
    thread.start()
    return jsonify({"ok": True})


@app.route("/stop", methods=["POST"])
def stop():
    ig_downloader.stop_download()
    with _lock:
        _state["status"] = "idle"
    return jsonify({"ok": True})


@app.route("/stream")
def stream():
    """Server-Sent Events — pushes live log lines to the browser."""
    def generate():
        # First, replay any already-accumulated entries (page reload mid-run).
        with _lock:
            backlog = list(_state["progress"])
        for entry in backlog:
            yield f"data: {json.dumps(entry)}\n\n"

        # Then stream new ones as they arrive.
        while True:
            try:
                entry = _queue.get(timeout=30)
                yield f"data: {json.dumps(entry)}\n\n"
                if entry["type"] == "done":
                    break
            except queue.Empty:
                yield ": heartbeat\n\n"  # keep connection alive

    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/status")
def status():
    with _lock:
        return jsonify({
            "status":  _state["status"],
            "summary": _state["summary"],
        })


if __name__ == "__main__":
    print("=" * 48)
    print("  Instagram Photo Downloader — Web UI")
    print("  Open: http://localhost:5000")
    print("=" * 48)
    app.run(debug=False, port=5000, threaded=True)

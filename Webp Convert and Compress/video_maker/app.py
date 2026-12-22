#!/usr/bin/env python3
"""Simple local web page for the video maker.

Double-click "Start Video Maker.bat" (or run: python app.py).
Works on Python 3.9, 3.10, 3.11 and newer.
Only uses the standard library, plus the same packages as make_video.py.
"""
import json
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
UI_FILE = HERE / "ui.html"
DEFAULT_MUSIC = HERE / "music.m4a"

PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".aac", ".ogg", ".m4b", ".flac"}
MAX_FILE_MB = 40

JOBS = {}
JOBS_LOCK = threading.Lock()


def friendly_exit(message):
    print("\n" + message + "\n")
    sys.exit(1)


def check_requirements():
    missing = []
    for mod, pip_name in (("cv2", "opencv-python"), ("numpy", "numpy"), ("PIL", "pillow")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pip_name)
    if missing:
        friendly_exit(
            "Some needed parts are not installed: " + ", ".join(missing) + "\n"
            "Run this command, then start the app again:\n"
            "  " + sys.executable + " -m pip install " + " ".join(missing)
        )
    if not shutil.which("ffmpeg"):
        friendly_exit(
            "FFmpeg was not found.\n"
            "Install FFmpeg for Windows and add it to the PATH, then start again.\n"
            "Download: https://www.gyan.dev/ffmpeg/builds/"
        )


def safe_suffix(name, allowed, fallback):
    suffix = Path(name or "").suffix.lower()
    return suffix if suffix in allowed else fallback


def job_dir(job):
    return Path(job["dir"])


def render_job(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        folder = job_dir(job)
        music_path = job.get("music")
        use_music = job.get("use_music", True)
        if not use_music:
            music = None
        elif music_path and Path(music_path).exists():
            music = Path(music_path)
        else:
            music = DEFAULT_MUSIC
        job["state"] = "working"
        job["progress"] = 1
        job["message"] = "Starting..."

    def on_progress(pct, msg):
        with JOBS_LOCK:
            if job_id in JOBS:
                JOBS[job_id]["progress"] = pct
                JOBS[job_id]["message"] = msg

    try:
        import make_video
        output = folder / "out.mp4"
        make_video.make(folder / "photos", output, music, progress=on_progress)
        with JOBS_LOCK:
            JOBS[job_id].update(
                state="done", progress=100, message="Your video is ready!",
                video=str(output), filename=job.get("out_name") or "my_video.mp4",
            )
    except Exception as e:
        with JOBS_LOCK:
            if job_id in JOBS:
                JOBS[job_id].update(state="error", message=str(e) or "Could not make the video.")


class Handler(BaseHTTPRequestHandler):
    server_version = "VideoMaker/1.0"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, data, code=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, content_type, download_name=None, start=0, end=None):
        size = path.stat().st_size
        if end is None or end >= size:
            end = size - 1
        length = max(0, end - start + 1)
        self.send_response(206 if start else 200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if start:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        if download_name:
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % download_name)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def read_body(self, limit_mb=MAX_FILE_MB):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length > limit_mb * 1024 * 1024:
            raise ValueError("That file is larger than %d MB." % limit_mb)
        return self.rfile.read(length) if length else b""

    def route(self):
        parsed = urlparse(self.path)
        return parsed.path, parse_qs(parsed.query)

    def do_GET(self):
        path, query = self.route()
        if path in ("/", "/index.html"):
            data = UI_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return

        m = re.match(r"^/api/jobs/([a-f0-9]+)/(status|video)$", path)
        if not m:
            self.send_json({"error": "Not found"}, 404)
            return
        job_id, action = m.group(1), m.group(2)
        with JOBS_LOCK:
            job = dict(JOBS.get(job_id) or {})
        if not job:
            self.send_json({"error": "This job no longer exists. Please start again."}, 404)
            return
        if action == "status":
            self.send_json({
                "state": job["state"], "progress": job.get("progress", 0),
                "message": job.get("message", ""), "filename": job.get("filename") or "my_video.mp4",
            })
            return

        if job.get("state") != "done" or not job.get("video"):
            self.send_json({"error": "The video is not ready yet."}, 409)
            return
        video_path = Path(job["video"])
        if not video_path.exists():
            self.send_json({"error": "The video file is missing."}, 404)
            return
        start, end = 0, None
        rng = self.headers.get("Range")
        if rng:
            rm = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
            if rm:
                if rm.group(1):
                    start = int(rm.group(1))
                if rm.group(2):
                    end = int(rm.group(2))
        download = query.get("download") == ["1"]
        name = job.get("filename") or "my_video.mp4"
        self.send_file(video_path, "video/mp4", name if download else None, start, end)

    def do_POST(self):
        path, query = self.route()

        if path == "/api/jobs":
            job_id = uuid.uuid4().hex[:16]
            folder = Path(tempfile.mkdtemp(prefix="video_maker_"))
            (folder / "photos").mkdir()
            with JOBS_LOCK:
                JOBS[job_id] = {
                    "dir": str(folder), "state": "uploading", "progress": 0,
                    "message": "", "photos": 0, "music": None, "use_music": True,
                    "created": time.time(),
                }
            self.send_json({"id": job_id})
            return

        m = re.match(r"^/api/jobs/([a-f0-9]+)/(photo/(\d+)|music|start)$", path)
        if not m:
            self.send_json({"error": "Not found"}, 404)
            return
        job_id, action, index = m.group(1), m.group(2), m.group(3)
        with JOBS_LOCK:
            job = JOBS.get(job_id)
        if not job:
            self.send_json({"error": "This job no longer exists. Please start again."}, 404)
            return
        try:
            if action.startswith("photo/"):  # photo upload
                idx = int(index)
                if idx < 0 or idx > 4:
                    raise ValueError("Bad photo number.")
                name = (query.get("name") or ["photo.jpg"])[0]
                ext = safe_suffix(name, PHOTO_EXTS, None)
                if not ext:
                    raise ValueError("Please use JPG, PNG, WEBP or BMP photos.")
                data = self.read_body()
                if not data:
                    raise ValueError("The photo file is empty.")
                photos_dir = job_dir(job) / "photos"
                for old in photos_dir.glob("%02d.*" % (idx + 1)):
                    old.unlink()
                (photos_dir / ("%02d%s" % (idx + 1, ext))).write_bytes(data)
                self.send_json({"ok": True})
                return

            if action == "music":  # music upload
                name = (query.get("name") or ["music.mp3"])[0]
                ext = safe_suffix(name, AUDIO_EXTS, ".mp3")
                data = self.read_body()
                if not data:
                    raise ValueError("The music file is empty.")
                for old in job_dir(job).glob("music.*"):
                    old.unlink()
                target = job_dir(job) / ("music" + ext)
                target.write_bytes(data)
                with JOBS_LOCK:
                    job["music"] = str(target)
                self.send_json({"ok": True})
                return

            if action == "start":
                body = self.read_body(limit_mb=1)
                opts = json.loads(body.decode("utf-8") or "{}")
                photos_dir = job_dir(job) / "photos"
                count = len(list(photos_dir.iterdir()))
                if count != 5:
                    raise ValueError("Please add exactly 5 photos. You have %d." % count)
                with JOBS_LOCK:
                    if job["state"] == "working":
                        raise ValueError("This video is already being made.")
                    job["state"] = "working"
                    job["use_music"] = bool(opts.get("music", True))
                    job["out_name"] = "my_video.mp4"
                thread = threading.Thread(target=render_job, args=(job_id,), daemon=True)
                thread.start()
                self.send_json({"ok": True})
                return
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:
            self.send_json({"error": "Something went wrong: %s" % (e,)}, 500)


def find_port(start=8765):
    for port in range(start, start + 20):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    return start


def main():
    check_requirements()
    port = find_port(8765)
    args = sys.argv[1:]
    no_browser = "--no-browser" in args
    if "--port" in args:
        try:
            port = int(args[args.index("--port") + 1])
        except (IndexError, ValueError):
            pass
    url = "http://127.0.0.1:%d/" % port
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("Photo to Video Maker is running at " + url)
    print("Keep this window open while you use it. Press Ctrl+C to stop.")
    if not no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

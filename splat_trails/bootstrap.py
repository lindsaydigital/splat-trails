"""Starts Splat Trails from the Mac app.

On first launch it installs the Python libraries listed in app_requirements.txt into
~/Library/Application Support/Splat Trails, showing progress in the browser, then switches to the app on the same
address. Standard library only: this runs before anything is installed.

Talks to the native launcher through stdout lines:
    SPLAT_TRAILS_URL <url>              the address to open
    SPLAT_TRAILS_ALREADY_RUNNING <url>  another copy is serving; open it and exit
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REQUIREMENTS = HERE / "app_requirements.txt"
SETUP_PAGE = HERE / "web" / "setup" / "index.html"
STYLE = HERE / "web" / "app" / "style.css"
SUPPORT = Path(os.environ.get("SPLAT_TRAILS_HOME") or Path.home() / "Library" / "Application Support" / "Splat Trails")
SITE = SUPPORT / f"python{sys.version_info.major}.{sys.version_info.minor}-packages"
MARKER = SITE / ".installed"
WORKSPACE = Path(os.environ.get("SPLAT_TRAILS_WORKSPACE") or Path.home() / "SplatTrails")
APPROX_DOWNLOAD_MB = 175          # measured for app_requirements.txt on macOS arm64; only used to scale the bar
CHECK_IMPORTS = "import numpy, scipy, PIL, torch, torchvision, sharp, imageio_ffmpeg; print(torch.__version__)"


def say(*parts: str) -> None:
    print(*parts, flush=True)


def wanted() -> str:
    return hashlib.sha256(REQUIREMENTS.read_bytes() + sys.version.encode()).hexdigest()[:16]


def installed() -> bool:
    return MARKER.exists() and MARKER.read_text().strip() == wanted()


# ---- port ---------------------------------------------------------------------------------------------------------
def ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1.5) as r:
            j = json.load(r)
            return "workspace" in j or "setup" in j
    except Exception:
        return False


def pick_port() -> tuple[int, bool]:
    """The first port from 8765 that is free, or that already runs Splat Trails (then True)."""
    for port in range(8765, 8800):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                if ours(port):
                    return port, True
                continue
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port, False
            except OSError:
                continue
    raise SystemExit("No free port between 8765 and 8799.")


# ---- installer ----------------------------------------------------------------------------------------------------
class Installer:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.done = threading.Event()
        self.reset()

    def reset(self) -> None:
        self.state = {
            "setup": True, "error": None, "log": [], "finished": False,
            "steps": [
                {"id": "python", "label": "Python", "state": "done", "note": f"{sys.version.split()[0]}, included"},
                {"id": "download", "label": "Download libraries", "state": "todo", "pct": 0, "note": f"about {APPROX_DOWNLOAD_MB} MB, once"},
                {"id": "install", "label": "Install libraries", "state": "todo", "pct": 0, "note": ""},
                {"id": "check", "label": "Check everything loads", "state": "todo", "pct": 0, "note": ""},
            ],
        }

    def step(self, sid: str, **kw) -> None:
        with self.lock:
            next(s for s in self.state["steps"] if s["id"] == sid).update(kw)

    def log(self, line: str) -> None:
        with self.lock:
            self.state["log"] = (self.state["log"] + [line])[-300:]

    def snapshot(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.state))

    def start(self) -> None:
        threading.Thread(target=self.run, daemon=True).start()

    def run(self) -> None:
        tmp = SUPPORT / (SITE.name + ".new")
        try:
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            self.pip(tmp)
            self.check(tmp)
            shutil.rmtree(SITE, ignore_errors=True)
            tmp.rename(SITE)
            MARKER.write_text(wanted())
            shutil.rmtree(SUPPORT / "pip-cache", ignore_errors=True)    # ~175 MB we won't need again
            with self.lock:
                self.state["finished"] = True
            self.done.set()
        except Exception as e:
            self.log(f"ERROR: {e}")
            with self.lock:
                self.state["error"] = str(e)
                for s in self.state["steps"]:
                    if s["state"] == "run":
                        s["state"] = "error"

    def pip(self, target: Path) -> None:
        env = {**os.environ, "PIP_CACHE_DIR": str(SUPPORT / "pip-cache"), "PYTHONNOUSERSITE": "1",
               "SETUPTOOLS_SCM_PRETEND_VERSION_FOR_SHARP": "0.1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
        cmd = [sys.executable, "-m", "pip", "install", "--target", str(target), "--prefer-binary", "--no-input",
               "--progress-bar", "raw", "--no-warn-script-location", "-r", str(REQUIREMENTS)]
        self.step("download", state="run", note="finding packages…")
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, bufsize=1)
        finished_mb, cur_name, cur_total, files = 0.0, "", 0, 0
        for line in self.proc.stdout:
            line = line.rstrip()
            m = re.match(r"Progress (\d+) of (\d+)", line)
            if m:
                done, total = int(m[1]), int(m[2]) or cur_total
                mb = finished_mb + done / 1e6
                self.step("download", pct=min(99, 100 * mb / APPROX_DOWNLOAD_MB),
                          note=f"{cur_name} · {done / 1e6:.0f} of {total / 1e6:.0f} MB" if total > 2e6 else f"{cur_name}")
                if total and done >= total:
                    finished_mb, files = finished_mb + total / 1e6, files + 1
                continue
            self.log(line)
            m = re.match(r"\s*Downloading (\S+?)(?:-\d[^ ]*)? \(([\d.]+) (kB|MB|GB)\)", line)
            if m:
                cur_name = m[1]
                cur_total = int(float(m[2]) * {"kB": 1e3, "MB": 1e6, "GB": 1e9}[m[3]])
            elif line.startswith("Collecting "):
                self.step("download", note=f"checking {line.split()[1].split('==')[0].split('@')[0]}")
            elif line.startswith("Installing collected packages"):
                self.step("download", state="done", pct=100, note=f"{finished_mb:.0f} MB downloaded" if finished_mb else "from cache")
                self.step("install", state="run", note="unpacking (a minute or two)…")
            elif "Building wheel for" in line:
                self.step("download", note="preparing SHARP…")
        code = self.proc.wait()
        self.proc = None
        if code != 0:
            raise RuntimeError("Installing the libraries failed. Check your internet connection and try again.")
        self.step("download", state="done", pct=100)
        self.step("install", state="done", pct=100, note="")

    def check(self, target: Path) -> None:
        self.step("check", state="run", note="loading PyTorch and SHARP…")
        env = {**os.environ, "PYTHONPATH": str(target), "PYTHONNOUSERSITE": "1"}
        r = subprocess.run([sys.executable, "-c", CHECK_IMPORTS], capture_output=True, text=True, env=env)
        if r.returncode != 0:
            self.log(r.stderr[-3000:])
            raise RuntimeError("The libraries installed but don't load. See the log.")
        self.step("check", state="done", pct=100, note=f"PyTorch {r.stdout.strip()}")

    def kill(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


# ---- setup server -------------------------------------------------------------------------------------------------
def setup_handler(inst: Installer):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, body: bytes, ctype: str, code: int = 200) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/status":
                return self.send(json.dumps(inst.snapshot()).encode(), "application/json")
            if path == "/style.css":
                return self.send(STYLE.read_bytes(), "text/css")
            if path.startswith("/api/"):
                return self.send(b'{"error": "Setting up"}', "application/json", 503)
            return self.send(SETUP_PAGE.read_bytes(), "text/html; charset=utf-8")

        def do_POST(self):
            if self.path == "/api/setup/retry" and inst.snapshot()["error"]:
                inst.reset()
                inst.start()
            return self.send(b'{"ok": true}', "application/json")

    return H


def main() -> None:
    port, running = pick_port()
    url = f"http://127.0.0.1:{port}/"
    if running:
        say("SPLAT_TRAILS_ALREADY_RUNNING", url)
        return
    SUPPORT.mkdir(parents=True, exist_ok=True)
    # Apps opened from Finder start in "/". With pycache_prefix set, Python 3.12 then crashes importing modules
    # that have no file path ("string index out of range" in cache_from_source), which torch does when SHARP loads.
    os.chdir(SUPPORT)
    os.environ["SPLAT_TRAILS_APP"] = "1"
    inst = Installer()

    def stop(*_):
        inst.kill()
        os._exit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    if not installed():
        say(f"Setting up: installing libraries into {SITE}")
        srv = ThreadingHTTPServer(("127.0.0.1", port), setup_handler(inst))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        say("SPLAT_TRAILS_URL", url)
        inst.start()
        inst.done.wait()
        time.sleep(0.5)          # let the page see "finished"
        srv.shutdown()
        srv.server_close()
        say("Setup finished.")
        announce = False
    else:
        announce = True

    sys.path.insert(1, str(SITE))
    from splat_trails import __version__
    from splat_trails.server import serve
    app = serve(WORKSPACE, "127.0.0.1", port)
    say(f"Splat Trails {__version__} at {url} (projects in {WORKSPACE})")
    if announce:
        say("SPLAT_TRAILS_URL", url)
    app.serve_forever()


if __name__ == "__main__":
    main()

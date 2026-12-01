"""Local web app: a small JSON API plus static files. Standard library only; binds to 127.0.0.1 by default."""
from __future__ import annotations

import io
import json
import mimetypes
import re
import shutil
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np
from PIL import Image

from . import media, sharp_model
from .pipeline import STAGE_LABELS, Project, Runner, matte
from .settings import HELP, STAGES

WEB = Path(__file__).parent / "web"
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("application/octet-stream", ".spz")


def safe_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip()).strip("-")[:60]
    if not name:
        raise ValueError("Give the project a name (letters, numbers, - and _).")
    return name


class App:
    def __init__(self, workspace: Path):
        self.workspace = Path(workspace).expanduser()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.runner = Runner()

    def project(self, name: str) -> Project:
        p = Project(self.workspace / safe_name(name))
        if not p.data:
            raise FileNotFoundError(name)
        return p

    def projects(self) -> list[dict]:
        out = []
        for f in sorted(self.workspace.glob("*/project.json"), key=lambda f: f.stat().st_mtime, reverse=True):
            p = Project(f.parent)
            out.append({"name": p.name, "video": Path(p.data["video"]).name if p.data.get("video") else None,
                        "frames": p.n_frames(), "built": not p.stale_stages() and (p.root / "export/manifest.json").exists()})
        return out

    def describe(self, p: Project) -> dict:
        st = self.runner.snapshot()
        return {"project": p.data, "stale": p.stale_stages(), "estimate": p.estimate(), "help": HELP,
                "stages": [{"id": s, "label": STAGE_LABELS[s]} for s in STAGES],
                "f_px": round(p.settings.f_px, 1),
                "built": (p.root / "export/manifest.json").exists(),
                "status": st if st.get("project") == p.name else {"running": False}}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SplatTrails"

        def log_message(self, fmt, *args):   # quiet
            pass

        # responses ------------------------------------------------------------------------------------------
        def send(self, code: int, body: bytes = b"", ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def json(self, obj, code: int = 200) -> None:
            self.send(code, json.dumps(obj).encode())

        def error(self, code: int, msg: str) -> None:
            self.json({"error": msg}, code)

        def body_json(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def static(self, base: Path, rel: str) -> None:
            path = (base / rel).resolve()
            if not str(path).startswith(str(base.resolve())) or not path.is_file():
                return self.error(404, "Not found")
            self.send(200, path.read_bytes(), mimetypes.guess_type(path.name)[0] or "application/octet-stream")

        # routing ---------------------------------------------------------------------------------------------
        def do_GET(self):
            self.route("GET")

        def do_HEAD(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def do_PUT(self):
            self.route("PUT")

        def route(self, method: str) -> None:
            url = urlparse(self.path)
            parts = [unquote(x) for x in url.path.strip("/").split("/") if x]
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                if not parts or parts[0] in ("app.js", "style.css", "index.html"):
                    return self.static(WEB / "app", parts[0] if parts else "index.html")
                if parts[0] == "projects" and len(parts) >= 3 and parts[2] == "export":
                    p = app.project(parts[1])
                    if method == "POST" and parts[-1] == "save-look":
                        return self.save_look(p, self.body_json())
                    return self.static(p.root / "export", "/".join(parts[3:]) or "index.html")
                if parts[0] == "api":
                    return self.api(method, parts[1:], q)
                self.error(404, "Not found")
            except FileNotFoundError:
                self.error(404, "No such project")
            except (ValueError, RuntimeError) as e:
                self.error(400, str(e))
            except BrokenPipeError:
                pass

        def api(self, method: str, parts: list[str], q: dict) -> None:
            if parts == ["status"]:
                return self.json({"license_accepted": sharp_model.license_accepted(), "license_url": sharp_model.LICENSE_URL,
                                  "sharp_installed": sharp_model.sharp_installed(), "ffmpeg": media.ffmpeg_exe() is not None,
                                  "workspace": str(app.workspace), "runner": app.runner.snapshot(),
                                  "requirements": sharp_model.requirements()})
            if parts == ["license", "accept"] and method == "POST":
                sharp_model.accept_license()
                return self.json({"ok": True})
            if parts == ["stop"] and method == "POST":
                app.runner.stop()
                return self.json({"ok": True})
            if parts == ["projects"]:
                if method == "POST":
                    p = Project.create(app.workspace, safe_name(self.body_json().get("name", "")))
                    return self.json(app.describe(p))
                return self.json(app.projects())
            if len(parts) >= 2 and parts[0] == "projects":
                p = app.project(parts[1])
                action = parts[2] if len(parts) > 2 else ""
                if action == "" and method == "GET":
                    return self.json(app.describe(p))
                if action == "video" and method == "PUT":
                    return self.upload(p, q.get("filename", "video.mov"))
                if action == "video-path" and method == "POST":
                    path = Path(self.body_json().get("path", "")).expanduser()
                    if not path.is_file():
                        raise ValueError(f"No file at {path}")
                    p.set_video(path)
                    return self.json(app.describe(p))
                if action == "settings" and method == "POST":
                    p.update_settings(self.body_json())
                    return self.json(app.describe(p))
                if action == "build" and method == "POST":
                    only = self.body_json().get("stages")
                    if not app.runner.start(p, only):
                        raise RuntimeError("Something is already building.")
                    return self.json(app.describe(p))
                if action == "thumb":
                    if not p.video:
                        raise ValueError("No video yet.")
                    return self.send(200, media.thumbnail(p.video, float(q.get("t", 0)), int(q.get("w", 480))), "image/jpeg")
                if action == "matte-preview":
                    return self.matte_preview(p, q)
                if action == "export.zip":
                    return self.zip_export(p)
            self.error(404, "Unknown API call")

        # actions --------------------------------------------------------------------------------------------
        def upload(self, p: Project, filename: str) -> None:
            ext = Path(filename).suffix.lower() or ".mov"
            dest = p.root / f"source{ext}"
            left = int(self.headers.get("Content-Length") or 0)
            with open(dest, "wb") as f:
                while left > 0:
                    chunk = self.rfile.read(min(left, 8 << 20))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            p.data["video_name"] = filename
            p.set_video(dest)
            self.json(app.describe(p))

        def matte_preview(self, p: Project, q: dict) -> None:
            """The people matte on one frame with the given settings, before any SHARP work. Needs the frames."""
            frames = sorted((p.root / "frames").glob("f*.png"))
            if not frames or "extract" in p.stale_stages():
                raise ValueError("Extract the frames first (the Preview button does this).")
            s = p.settings
            for k in ("threshold", "sky"):
                if k in q:
                    setattr(s, k, int(float(q[k])))
            if "min_area" in q:
                s.min_area = float(q["min_area"])
            plate_png = p.root / "plate" / "plate.png"
            if not plate_png.exists():
                pick = np.unique(np.linspace(0, len(frames) - 1, min(len(frames), s.plate_frames)).round().astype(int))
                stack = np.stack([np.asarray(Image.open(frames[i]).convert("RGB")) for i in pick])
                (p.root / "plate").mkdir(exist_ok=True)
                Image.fromarray(np.median(stack, 0).astype(np.uint8)).save(plate_png)
            plate = np.asarray(Image.open(plate_png).convert("RGB")).astype(np.int16)
            i = min(int(float(q.get("i", 0.5)) * (len(frames) - 1)), len(frames) - 1)
            img = np.asarray(Image.open(frames[i]).convert("RGB")).astype(np.int16)
            H = plate.shape[0]
            from scipy import ndimage as ndi
            sky = np.zeros(plate.shape[:2], bool)
            if s.sky:
                sky = plate.min(-1) > s.sky
                sky[int(s.sky_rows * H):] = False
                sky = ndi.binary_dilation(sky, iterations=4)
            m = matte(img, plate, sky, s.threshold, s.min_area)
            view = (img * 0.3).astype(np.uint8)
            view[m] = img[m]
            view[sky & ~m] = (view[sky & ~m] * 0.5 + np.array([60, 90, 140])).clip(0, 255).astype(np.uint8)
            buf = io.BytesIO()
            Image.fromarray(view).resize((960, int(960 * H / plate.shape[1]))).save(buf, "JPEG", quality=85)
            self.send(200, buf.getvalue(), "image/jpeg")

        def save_look(self, p: Project, look: dict) -> None:
            allowed = {"len", "gap", "aFront", "peakAt", "aPeak", "fall", "rate", "fogNear", "fogDepth", "stack", "bgAlpha"}
            p.data["viewer"] = {k: float(v) for k, v in look.items() if k in allowed}
            p.save()
            mf = p.root / "export" / "manifest.json"
            if mf.exists():
                m = json.loads(mf.read_text())
                m["defaults"] = {**m.get("defaults", {}), **p.data["viewer"]}
                m["fog"] = {"near": m["defaults"]["fogNear"], "depth": m["defaults"]["fogDepth"]}
                mf.write_text(json.dumps(m))
            self.json({"ok": True})

        def zip_export(self, p: Project) -> None:
            exp = p.root / "export"
            if not (exp / "manifest.json").exists():
                raise ValueError("Build the project first.")
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
                for f in exp.rglob("*"):
                    if f.is_file():
                        z.write(f, f"{p.name}/{f.relative_to(exp)}")
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{p.name}.zip"')
            self.send_header("Content-Length", str(buf.tell()))
            self.end_headers()
            self.wfile.write(buf.getvalue())

    return Handler


def serve(workspace: Path, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(App(workspace)))

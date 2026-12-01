"""Video helpers built on ffmpeg.

Uses the ffmpeg on your PATH if there is one, otherwise the copy that the imageio-ffmpeg package installs
(it comes with SHARP), so the Mac app needs no Homebrew. Only `ffmpeg` is used, not `ffprobe`.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def ffmpeg_exe() -> str | None:
    """The Mac app always uses its own copy (same behaviour on every Mac); otherwise PATH first."""
    def bundled() -> str | None:
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return None
    if os.environ.get("SPLAT_TRAILS_APP"):
        return bundled() or shutil.which("ffmpeg")
    return shutil.which("ffmpeg") or bundled()


def ffmpeg_version() -> str:
    exe = ffmpeg_exe()
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=10).stdout.split()
        return out[2] if len(out) > 2 else "found"
    except Exception:
        return "found"


def require_ffmpeg() -> str:
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg not found. Install it (macOS: `brew install ffmpeg`) or `pip install imageio-ffmpeg`.")
    return exe


def probe(path: Path) -> dict:
    """Duration, size, frame rate and any lens information in the file's metadata (parsed from `ffmpeg -i`)."""
    exe = require_ffmpeg()
    text = subprocess.run([exe, "-hide_banner", "-i", str(path)], capture_output=True, text=True, errors="replace").stderr
    info = parse_ffmpeg_info(text)
    if not info:
        raise RuntimeError("No video stream found in this file.")
    return info


def parse_ffmpeg_info(text: str) -> dict | None:
    tags: dict[str, str] = {}
    video_line, rotation, duration = None, 0, 0.0
    section = None          # "format" while in the input's Metadata block, "video" in the first video stream's
    for line in text.splitlines():
        indent = len(line) - len(line.lstrip(" "))
        s = line.strip()
        if s.startswith("Input #"):
            section = None
        elif s == "Metadata:":
            section = "format" if indent == 2 else ("video" if section == "video_stream" else "other")
        elif s.startswith("Duration:"):
            section = None
            m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", s)
            if m:
                duration = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
        elif s.startswith("Stream #"):
            if " Video: " in s and video_line is None and "attached pic" not in s:
                video_line, section = s, "video_stream"
            else:
                section = "other"
        elif "rotation of" in s and section in ("video_stream", "video"):
            m = re.search(r"rotation of (-?[\d.]+)", s)
            if m:
                rotation = int(round(float(m[1])))
        elif ":" in s and section in ("format", "video"):
            key, _, value = s.partition(":")
            key = key.strip()
            if section == "format" or key not in tags:
                tags[key] = value.strip()
    if not video_line:
        return None
    codec = re.search(r"Video: (\w+)", video_line)
    size = re.search(r"\b(\d{2,5})x(\d{2,5})\b", video_line)
    fps = re.search(r"([\d.]+) fps", video_line) or re.search(r"([\d.]+) tbr", video_line)
    if not size:
        return None
    w, h = int(size[1]), int(size[2])
    if abs(rotation) in (90, 270):
        w, h = h, w
    return {
        "duration": duration,
        "width": w, "height": h,
        "fps": float(fps[1]) if fps else 0.0,
        "codec": codec[1] if codec else "",
        "lens_mm": lens_from_tags(tags),
        "lens_label": tags.get("com.blackmagic-design.camera.lensType") or tags.get("com.apple.quicktime.camera.lens_model"),
        "camera": tags.get("com.apple.quicktime.model") or tags.get("com.apple.proapps.manufacturer"),
    }


def lens_from_tags(tags: dict) -> float | None:
    """35 mm-equivalent focal length from common camera metadata, if present."""
    for key, value in tags.items():
        k = key.lower()
        if "35mm" in k.replace(" ", "").replace("_", "") or "focallength35" in k.replace(".", "").replace("_", ""):
            m = re.search(r"\d+(\.\d+)?", str(value))
            if m:
                return float(m.group())
    label = tags.get("com.blackmagic-design.camera.lensType") or ""   # e.g. "iPhone 16 Pro 24mm"
    m = re.search(r"(\d+(?:\.\d+)?)\s*mm", label)
    return float(m.group(1)) if m else None


def extract_frames(video: Path, out_dir: Path, start: float, end: float, fps: float, width: int) -> int:
    """Write fNNNN.png frames for [start, end) at the given rate and width. Returns the frame count."""
    exe = require_ffmpeg()
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("f*.png"):
        old.unlink()
    cmd = [exe, "-v", "error", "-y", "-ss", f"{start:.3f}"]
    if end > start:
        cmd += ["-t", f"{end - start:.3f}"]
    cmd += ["-i", str(video), "-vf", f"fps={fps},scale={width}:-2:flags=lanczos,format=rgb24",
            "-start_number", "0", str(out_dir / "f%04d.png")]
    subprocess.run(cmd, check=True, capture_output=True)
    return len(list(out_dir.glob("f*.png")))


def thumbnail(video: Path, t: float, width: int = 480) -> bytes:
    """One JPEG frame at time t."""
    exe = require_ffmpeg()
    return subprocess.run([exe, "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(video), "-frames:v", "1",
                           "-vf", f"scale={width}:-2", "-q:v", "4", "-f", "image2", "-c:v", "mjpeg", "-"],
                          capture_output=True, check=True).stdout

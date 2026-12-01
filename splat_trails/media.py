"""Video helpers built on ffmpeg / ffprobe."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise RuntimeError(f"{tool} not found. Install it (macOS: `brew install ffmpeg`) and try again.")


def probe(path: Path) -> dict:
    """Duration, size, frame rate and any lens information in the file's metadata."""
    require_ffmpeg()
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                         capture_output=True, text=True, check=True).stdout
    info = json.loads(out)
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        raise RuntimeError("No video stream found in this file.")
    num, den = (video.get("r_frame_rate") or "0/1").split("/")
    tags = {**info.get("format", {}).get("tags", {}), **video.get("tags", {})}
    rotation = 0
    for sd in video.get("side_data_list", []) or []:
        rotation = int(sd.get("rotation", rotation) or 0)
    w, h = int(video["width"]), int(video["height"])
    if abs(rotation) in (90, 270):
        w, h = h, w
    return {
        "duration": float(info["format"].get("duration") or video.get("duration") or 0),
        "width": w, "height": h,
        "fps": float(num) / float(den) if float(den) else 0.0,
        "codec": video.get("codec_name"),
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
    require_ffmpeg()
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("f*.png"):
        old.unlink()
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}"]
    if end > start:
        cmd += ["-t", f"{end - start:.3f}"]
    cmd += ["-i", str(video), "-vf", f"fps={fps},scale={width}:-2:flags=lanczos,format=rgb24",
            "-start_number", "0", str(out_dir / "f%04d.png")]
    subprocess.run(cmd, check=True, capture_output=True)
    return len(list(out_dir.glob("f*.png")))


def thumbnail(video: Path, t: float, width: int = 480) -> bytes:
    """One JPEG frame at time t."""
    require_ffmpeg()
    return subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(video), "-frames:v", "1",
                           "-vf", f"scale={width}:-2", "-q:v", "4", "-f", "image2", "-c:v", "mjpeg", "-"],
                          capture_output=True, check=True).stdout

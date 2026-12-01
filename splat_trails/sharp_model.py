"""Apple SHARP: one image in, about 1.2 million Gaussians out.

The SHARP code and weights are not part of this project. The code is installed from https://github.com/apple/ml-sharp
and the weights are downloaded from Apple on first use, only after the user has accepted Apple's model licence,
which allows use for research purposes only (see LICENSE_MODEL in that repository).
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np

MODEL_URL = "https://ml-site.cdn-apple.com/models/sharp/sharp_2572gikvuh.pt"
LICENSE_URL = "https://github.com/apple/ml-sharp/blob/main/LICENSE_MODEL"
ACCEPT_FILE = Path.home() / ".splat-trails" / "accepted-apple-model-license"
GRID = 768   # SHARP's output: 2 layers x 768 x 768 Gaussians, in image (row-major) order


def license_accepted() -> bool:
    return ACCEPT_FILE.exists()


def accept_license() -> None:
    ACCEPT_FILE.parent.mkdir(parents=True, exist_ok=True)
    ACCEPT_FILE.write_text(f"Accepted {LICENSE_URL} on {time.strftime('%Y-%m-%d %H:%M:%S')}\n")


def sharp_installed() -> bool:
    try:
        import sharp  # noqa: F401
        return True
    except ImportError:
        return False


def weights_path() -> Path:
    import torch
    return Path(torch.hub.get_dir()) / "checkpoints" / Path(MODEL_URL).name


def download_weights(path: Path, progress=None) -> None:
    """Fetch the weights from Apple into torch's cache, calling progress(done_bytes, total_bytes) as it goes."""
    import urllib.request
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with urllib.request.urlopen(MODEL_URL, timeout=60) as r, open(part, "wb") as f:
        total, done = int(r.headers.get("Content-Length") or 0), 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    part.replace(path)


def requirements() -> list[dict]:
    """What Splat Trails needs, whether it's here, and where to get it. Shown in the app's Requirements panel."""
    import platform
    import shutil
    import subprocess
    import sys

    from . import media
    in_app = bool(os.environ.get("SPLAT_TRAILS_APP"))

    def item(id, name, ok, state, link, how="", note=""):
        if in_app and how:
            how = ""   # the Mac app installs everything itself; a missing piece means a broken setup
            if not ok:
                note = (note + " " if note else "") + "Quit and reopen Splat Trails to repair it."
        return {"id": id, "name": name, "ok": ok, "state": state, "link": link, "how": how, "note": note}

    out = [item("python", "Python", sys.version_info >= (3, 10),
                platform.python_version() + (" · included" if in_app else ""), "https://www.python.org/downloads/",
                note="Included with the Mac app." if in_app else "3.10 or later.")]
    try:
        import torch
        dev = pick_device()
        out.append(item("torch", "PyTorch", True, f"{torch.__version__} · runs on {dev.upper()}", "https://pytorch.org/get-started/locally/",
                        note="Apple GPU (MPS) or NVIDIA (CUDA). CPU works but is very slow."))
    except ImportError:
        out.append(item("torch", "PyTorch", False, "not installed", "https://pytorch.org/get-started/locally/", "pip install torch"))
    out.append(item("sharp", "Apple SHARP code", sharp_installed(), "installed" if sharp_installed() else "not installed",
                    "https://github.com/apple/ml-sharp", "pip install git+https://github.com/apple/ml-sharp",
                    "Apple's sample code licence."))
    acc = license_accepted()
    out.append(item("license", "SHARP model licence", acc, "accepted" if acc else "needs your signature", LICENSE_URL,
                    note="Research purposes only. Accept it here before the first build."))
    try:
        w = weights_path()
        have = w.exists()
        out.append(item("weights", "SHARP model weights", have, f"downloaded · {w.stat().st_size / 1e9:.1f} GB" if have else
                        "downloads on first build (2.8 GB)", "https://github.com/apple/ml-sharp#readme", note="From Apple's server, after you accept the licence.",
                        ) | {"optional": not have})
    except ImportError:
        out.append(item("weights", "SHARP model weights", False, "needs PyTorch first", "https://github.com/apple/ml-sharp#readme"))
    ff, ver = media.ffmpeg_exe(), media.ffmpeg_version()
    bundled = bool(ff) and "imageio_ffmpeg" in ff
    out.append(item("ffmpeg", "ffmpeg", bool(ff), (ver + (" · included" if bundled else "")) if ff else "not found",
                    "https://ffmpeg.org/download.html", "brew install ffmpeg", "Reads the video and pulls out frames."))
    out.append(item("viewer", "Spark + three.js viewer", True, "included", "https://sparkjs.dev", note="MIT. Bundled with Splat Trails."))
    return out


def pick_device(name: str = "auto") -> str:
    import torch
    if name != "auto":
        return name
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


class Sharp:
    """Loads the model once; predict() returns the Gaussians for one RGB image as numpy arrays."""

    def __init__(self, device: str = "auto", progress=None):
        if not license_accepted():
            raise RuntimeError("Apple's SHARP model licence has not been accepted yet (see the app, or run "
                               "`splat-trails accept-license`).")
        if not sharp_installed():
            raise RuntimeError("SHARP is not installed: pip install git+https://github.com/apple/ml-sharp")
        import torch
        from sharp.models import PredictorParams, create_predictor
        self.torch = torch
        self.device = torch.device(pick_device(device))
        path = weights_path()
        if not path.exists():
            download_weights(path, progress)
        state = torch.load(path, map_location="cpu", weights_only=True)
        self.model = create_predictor(PredictorParams())
        self.model.load_state_dict(state)
        self.model.eval().to(self.device)

    def predict(self, image: np.ndarray, f_px: float) -> dict:
        from sharp.cli.predict import predict_image
        g = predict_image(self.model, image, f_px, self.device)
        if self.device.type == "mps":
            self.torch.mps.synchronize()
        return {
            "mean": g.mean_vectors[0].float().cpu().numpy(),                    # OpenCV camera: x right, y down, z forward
            "scale": g.singular_values[0].cpu().numpy().astype(np.float16),
            "quat": g.quaternions[0].cpu().numpy().astype(np.float16),          # w, x, y, z
            "color": g.colors[0].cpu().numpy().astype(np.float16),              # linear RGB
            "opacity": g.opacities[0].cpu().numpy().astype(np.float16),
        }

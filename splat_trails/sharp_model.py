"""Apple SHARP: one image in, about 1.2 million Gaussians out.

The SHARP code and weights are not part of this project. The code is installed from https://github.com/apple/ml-sharp
and the weights are downloaded from Apple on first use, only after the user has accepted Apple's model licence,
which allows use for research purposes only (see LICENSE_MODEL in that repository).
"""
from __future__ import annotations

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

    def __init__(self, device: str = "auto"):
        if not license_accepted():
            raise RuntimeError("Apple's SHARP model licence has not been accepted yet (see the app, or run "
                               "`splat-trails accept-license`).")
        if not sharp_installed():
            raise RuntimeError("SHARP is not installed: pip install git+https://github.com/apple/ml-sharp")
        import torch
        from sharp.models import PredictorParams, create_predictor
        self.torch = torch
        self.device = torch.device(pick_device(device))
        state = torch.hub.load_state_dict_from_url(MODEL_URL, progress=True)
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

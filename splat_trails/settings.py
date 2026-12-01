"""Build settings: what has to be decided before a video is converted.

Each setting belongs to the pipeline stage that first uses it. Changing a setting only reruns that stage and the
ones after it, so tuning the splat density re-exports in seconds without running SHARP again.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, fields

# Stages in order. A stage's fingerprint covers its own settings plus every earlier stage's.
STAGES = ["extract", "sharp", "plate", "scales", "matte", "export"]

# Width of the reference frame that a "35 mm equivalent" focal length is measured against.
#   iphone: Apple quotes the 4:3 photo diagonal (43.27 mm); 16:9 video uses the full sensor width -> 0.8 * 43.27
#   fullframe: a 36 mm wide full-frame sensor, the usual meaning for other cameras
LENS_REFERENCE_MM = {"iphone": 34.62, "fullframe": 36.0}


@dataclass
class Settings:
    # extract: which part of the video, and how it is sampled
    start: float = 0.0             # s
    end: float = 0.0               # s; 0 = end of the video
    fps: float = 15.0              # frames per second taken from the video (each one runs through SHARP)
    width: int = 1920              # frame width in px (SHARP works at 1536 x 1536 internally, so more adds little)

    # sharp: the lens
    lens_mm: float = 24.0          # 35 mm-equivalent focal length
    lens_reference: str = "iphone" # how lens_mm is defined, see LENS_REFERENCE_MM
    device: str = "auto"           # auto / mps / cuda / cpu (not part of the fingerprint)

    # plate: the empty background
    plate_frames: int = 64         # frames used for the per-pixel median

    # matte: which pixels are people (or anything else that moves)
    threshold: int = 25            # colour difference from the empty background (0-255) that counts as "moving"
    min_area: float = 0.0004       # smallest kept blob, as a fraction of the frame
    sky: int = 170                 # ignore background pixels brighter than this in the top of the frame (0 = off)
    sky_rows: float = 0.45         # ...in this top fraction of the frame

    # export: the splats
    step: int = 3                  # keep every Nth pixel-grid cell in each direction (2 = dense, 5 = sparse)
    splat_size: float = 1.2        # splat size relative to the gap between kept cells (1.0 just closes the gaps)
    back_layer: str = "auto"       # SHARP's second layer: auto (only real back sides), all, none
    background: bool = True        # include the empty background as one splat
    background_step: int = 3       # grid step for the background splat

    @property
    def f_px(self) -> float:
        return self.width * self.lens_mm / LENS_REFERENCE_MM.get(self.lens_reference, 36.0)

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})

    def to_dict(self) -> dict:
        return asdict(self)

    def stage_fingerprints(self) -> dict[str, str]:
        own = {
            "extract": ["start", "end", "fps", "width"],
            "sharp": ["lens_mm", "lens_reference"],
            "plate": ["plate_frames"],
            "scales": [],
            "matte": ["threshold", "min_area", "sky", "sky_rows"],
            "export": ["step", "splat_size", "back_layer", "background", "background_step"],
        }
        d, out, chain = self.to_dict(), {}, ""
        for stage in STAGES:
            chain = hashlib.sha1((chain + json.dumps({k: d[k] for k in own[stage]}, sort_keys=True)).encode()).hexdigest()[:12]
            out[stage] = chain
        return out


# Shown next to each control in the app.
HELP = {
    "start": "Where the trail clip starts.",
    "end": "Where it ends. Every sampled frame takes a few seconds in SHARP, so keep clips short (10-30 s).",
    "fps": "Frames taken per second of video. 15 is smooth with a 2-frame trail gap; lower is faster to build.",
    "width": "Frame width given to SHARP. 1920 is plenty; SHARP resamples to 1536 x 1536 anyway.",
    "lens_mm": "35 mm-equivalent focal length. Read from Blackmagic Camera metadata when present (iPhone main lens: 24).",
    "lens_reference": "iPhone numbers refer to the 4:3 photo diagonal; most other cameras to a 36 mm full-frame width.",
    "threshold": "How different from the empty background a pixel must be to count as moving. Raise it for wind in trees.",
    "min_area": "Smallest moving blob kept, as a share of the frame. Raise it to drop leaves and flicker.",
    "sky": "Bright background above the horizon is ignored, so sky flickering through branches is not kept. 0 = off.",
    "step": "Keep every Nth grid cell. 2 = detailed (about 4x the splats of 4), 3 = painterly, 4-5 = loose.",
    "splat_size": "Splat size relative to the gaps. 1.0 just closes them; 1.2-1.5 softens and fills.",
    "back_layer": "SHARP predicts a second layer behind each pixel; 95% of it duplicates the front. Auto keeps only real back sides and folds the duplicates into the front's opacity; All doubles the splats; None keeps the front only.",
    "background": "Include the empty street as one static splat behind the trails.",
}

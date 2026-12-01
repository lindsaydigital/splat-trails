"""The Splat Trails pipeline, as resumable stages.

    extract  video -> frames/fNNNN.png                       (ffmpeg)
    sharp    each frame -> raw/fNNNN.npz                     (Apple SHARP, ~1.2M Gaussians per frame)
    plate    per-pixel median of the frames -> the empty background, also run through SHARP
    scales   SHARP's depth scale "breathes" a few % per frame; measure it on pixels that match the background
    matte    pixels that differ from the background (people, cars, reflections) -> matte/fNNNN.npy
    export   thin the matte's Gaussians, fix the scale, write frames/fNNNN.spz + the viewer -> export/

A project lives in one folder (see Project). Each stage records a fingerprint of the settings it used; changing a
setting reruns that stage and everything after it, and nothing before it.
"""
from __future__ import annotations

import json
import math
import shutil
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

from . import media
from .settings import STAGES, Settings
from .sharp_model import GRID, Sharp
from .spz import write_spz

WEB = Path(__file__).parent / "web"
TRAIL_LOOK = {   # viewer defaults: the look settled on for the Portland crosswalk
    "len": 3.67, "aFront": 0.0, "peakAt": 0.35, "aPeak": 0.34, "fall": 2.2, "rate": 1.0,
    "fogNear": 3.0, "fogDepth": 32.5, "stack": 0.1, "bgAlpha": 1.0,
}
STAGE_LABELS = {"extract": "Extract frames", "sharp": "SHARP on each frame", "plate": "Empty background",
                "scales": "Steady the depth scale", "matte": "Find people", "export": "Splats + viewer"}


class Cancelled(Exception):
    pass


class Project:
    """~/SplatTrails/<name>/ : project.json, frames/, raw/, plate/, matte/, scales.json, export/."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.file = self.root / "project.json"
        self.data = json.loads(self.file.read_text()) if self.file.exists() else {}

    @classmethod
    def create(cls, workspace: Path, name: str) -> "Project":
        p = cls(Path(workspace) / name)
        p.root.mkdir(parents=True, exist_ok=True)
        if not p.data:
            p.data = {"name": name, "created": time.strftime("%Y-%m-%d %H:%M"), "settings": Settings().to_dict(),
                      "done": {}, "viewer": dict(TRAIL_LOOK)}
            p.save()
        return p

    @property
    def name(self) -> str:
        return self.data.get("name", self.root.name)

    @property
    def settings(self) -> Settings:
        return Settings.from_dict(self.data.get("settings"))

    def save(self) -> None:
        self.file.write_text(json.dumps(self.data, indent=1))

    def dir(self, sub: str) -> Path:
        d = self.root / sub
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def video(self) -> Path | None:
        v = self.data.get("video")
        return Path(v) if v else None

    def set_video(self, path: Path) -> dict:
        info = media.probe(path)
        self.data["video"] = str(path)
        self.data["probe"] = info
        s = self.settings
        s.start, s.end = 0.0, round(info["duration"], 2)
        if info.get("lens_mm"):
            s.lens_mm = info["lens_mm"]
            s.lens_reference = "iphone" if "iphone" in (info.get("lens_label") or info.get("camera") or "").lower() else s.lens_reference
        s.width = min(s.width, info["width"])
        self.data["settings"] = s.to_dict()
        self.data["done"] = {}
        self.save()
        return info

    def update_settings(self, changes: dict) -> Settings:
        s = Settings.from_dict({**self.data.get("settings", {}), **changes})
        self.data["settings"] = s.to_dict()
        self.save()
        return s

    def stale_stages(self) -> list[str]:
        """Stages that must (re)run with the current settings."""
        fp, done = self.settings.stage_fingerprints(), self.data.get("done", {})
        for i, st in enumerate(STAGES):
            if done.get(st) != fp[st]:
                return STAGES[i:]
        return []

    def n_frames(self) -> int:
        return int(self.data.get("frames", 0))

    def frame_ids(self) -> list[int]:
        return list(range(self.n_frames()))

    def estimate(self) -> dict:
        """Rough numbers shown in the app before building."""
        s, info = self.settings, self.data.get("probe") or {}
        dur = max(0.0, (s.end or info.get("duration", 0)) - s.start)
        frames = int(dur * s.fps)
        sec_per_frame = float(self.data.get("sec_per_frame", 6.5))
        per_cell = 2 if s.back_layer == "all" else (1.03 if s.back_layer == "auto" else 1)
        cells = (GRID / s.step) ** 2
        people_share = float(self.data.get("people_share", 0.05))   # measured after the matte stage
        return {
            "frames": frames,
            "sharp_minutes": round(frames * sec_per_frame / 60, 1),
            "raw_gb": round(frames * 0.04, 1),
            "splats_per_frame": int(cells * per_cell * people_share),
            "background_splats": int((GRID / s.background_step) ** 2 * per_cell) if s.background else 0,
            "export_mb": round((frames * cells * per_cell * people_share + ((GRID / s.background_step) ** 2 if s.background else 0)) * 10 / 1e6, 1),
            "people_share_measured": "people_share" in self.data,
        }


class Runner:
    """Runs a project's stale stages in a background thread and reports progress."""

    def __init__(self):
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.cancel = threading.Event()
        self.status: dict = {"running": False}
        self._sharp: Sharp | None = None

    # progress -------------------------------------------------------------------------------------------------
    def _set(self, **kw) -> None:
        with self.lock:
            self.status.update(kw)

    def _log(self, msg: str) -> None:
        with self.lock:
            self.status.setdefault("log", []).append(f"{time.strftime('%H:%M:%S')}  {msg}")
            self.status["log"] = self.status["log"][-200:]

    def _tick(self, done: int, total: int, started: float) -> None:
        if self.cancel.is_set():
            raise Cancelled()
        el = time.time() - started
        eta = el / done * (total - done) if done else None
        self._set(done=done, total=total, eta=round(eta) if eta is not None else None)

    def snapshot(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.status))

    # control --------------------------------------------------------------------------------------------------
    def start(self, project: Project, stages: list[str] | None = None) -> bool:
        if self.thread and self.thread.is_alive():
            return False
        self.cancel.clear()
        todo = stages or project.stale_stages()
        self.status = {"running": True, "project": project.name, "stages": todo, "stage": None, "log": [], "error": None}
        self.thread = threading.Thread(target=self._run, args=(project, todo), daemon=True)
        self.thread.start()
        return True

    def stop(self) -> None:
        self.cancel.set()

    def _run(self, project: Project, todo: list[str]) -> None:
        try:
            for st in todo:
                self._set(stage=st, label=STAGE_LABELS[st], done=0, total=0, eta=None)
                self._log(f"{STAGE_LABELS[st]}…")
                t0 = time.time()
                getattr(self, f"_stage_{st}")(project)
                project.data.setdefault("done", {})[st] = project.settings.stage_fingerprints()[st]
                project.save()
                with self.lock:
                    self.status.setdefault("times", {})[st] = round(time.time() - t0)
                project.data.setdefault("times", {})[st] = round(time.time() - t0)
                project.save()
                self._log(f"{STAGE_LABELS[st]}: done in {time.time() - t0:.0f} s")
            self._set(running=False, stage=None, finished=True)
        except Cancelled:
            self._log("Stopped. Run again to continue where it left off.")
            self._set(running=False, stopped=True)
        except Exception as e:   # surfaced in the app; the full traceback goes to stderr (the Mac app's launcher.log)
            import traceback
            traceback.print_exc()
            self._log(f"Error: {e}")
            self._set(running=False, error=str(e))

    def _model(self, project: Project) -> Sharp:
        if self._sharp is None:
            self._log("Loading SHARP…")
            t0 = time.time()

            def progress(done: int, total: int) -> None:
                if done == 0 or done % (64 << 20) < (1 << 20) or done == total:
                    if done < (2 << 20):
                        self._log("Downloading the SHARP model from Apple (2.8 GB, first build only)…")
                    self._set(sub="Downloading the SHARP model", unit="MB")
                    self._tick(done >> 20, max(total, 1) >> 20, t0)

            self._sharp = Sharp(project.settings.device, progress)
            self._set(sub=None, unit=None, done=0, total=0, eta=None)
            self._log(f"SHARP on {self._sharp.device}")
        return self._sharp

    # stages ---------------------------------------------------------------------------------------------------
    def _stage_extract(self, p: Project) -> None:
        s = p.settings
        if not p.video or not p.video.exists():
            raise RuntimeError("No video. Drop one into the app first.")
        end = s.end or p.data["probe"]["duration"]
        n = media.extract_frames(p.video, p.dir("frames"), s.start, end, s.fps, s.width)
        if n < 2:
            raise RuntimeError("Fewer than 2 frames in that range.")
        p.data["frames"] = n
        for d in ("raw", "matte", "plate"):   # different frames: drop everything derived from the old ones
            shutil.rmtree(p.root / d, ignore_errors=True)
        p.save()
        self._log(f"{n} frames at {s.fps:g} fps, {s.width} px wide")

    def _stage_sharp(self, p: Project) -> None:
        s, raw = p.settings, p.dir("raw")
        if p.data.get("done", {}).get("sharp_fpx") != round(s.f_px, 2):   # focal length changed: redo all
            for f in raw.glob("f*.npz"):
                f.unlink()
        model, ids, t0 = self._model(p), p.frame_ids(), time.time()
        todo = [i for i in ids if not (raw / f"f{i:04d}.npz").exists()]
        for k, i in enumerate(todo):
            img = np.asarray(Image.open(p.root / "frames" / f"f{i:04d}.png").convert("RGB"))
            t = time.time()
            np.savez(raw / f"f{i:04d}.npz", **model.predict(img, s.f_px), f_px=s.f_px, image_wh=img.shape[1::-1])
            p.data["sec_per_frame"] = round(time.time() - t, 2)
            self._tick(k + 1, len(todo), t0)
        p.data.setdefault("done", {})["sharp_fpx"] = round(s.f_px, 2)
        p.save()

    def _stage_plate(self, p: Project) -> None:
        s, ids, plate = p.settings, p.frame_ids(), p.dir("plate")
        pick = np.unique(np.linspace(0, len(ids) - 1, min(len(ids), s.plate_frames)).round().astype(int))
        stack = np.stack([np.asarray(Image.open(p.root / "frames" / f"f{i:04d}.png").convert("RGB")) for i in pick])
        img = np.median(stack, 0).astype(np.uint8)
        Image.fromarray(img).save(plate / "plate.png")
        self._tick(1, 2, time.time())
        np.savez(plate / "plate.npz", **self._model(p).predict(img, s.f_px), f_px=s.f_px, image_wh=img.shape[1::-1])

    def _stage_scales(self, p: Project) -> None:
        """SHARP picks a slightly different overall depth scale for every frame (about +-3%, following what is in
        view). Divide it out: s_t = median ratio of a frame's depth to the reference depth over the pixels that
        match the empty background. No ground truth needed."""
        from scipy.ndimage import binary_erosion
        ids, t0 = p.frame_ids(), time.time()
        plate = np.asarray(Image.open(p.root / "plate" / "plate.png").convert("RGB")).astype(np.int16)
        H, W = plate.shape[:2]
        px, py = grid_to_pixels(W, H)
        z_of = lambda i: np.load(p.root / "raw" / f"f{i:04d}.npz")["mean"][: GRID * GRID, 2].reshape(GRID, GRID)
        sample = np.unique(np.linspace(0, len(ids) - 1, min(len(ids), 120)).round().astype(int))
        z_ref = np.median(np.stack([z_of(i) for i in sample]), 0)
        near = z_ref < np.percentile(z_ref, 90)                      # skip sky and the far end, whose depth is arbitrary
        scales = {}
        for k, i in enumerate(ids):
            img = np.asarray(Image.open(p.root / "frames" / f"f{i:04d}.png").convert("RGB")).astype(np.int16)
            match = binary_erosion(np.abs(img - plate).max(-1) <= 10, iterations=3)[py][:, px] & near
            z = z_of(i)
            scales[i] = float(np.median(z[match] / z_ref[match])) if match.sum() > 1000 else 1.0
            self._tick(k + 1, len(ids), t0)
        zp = np.load(p.root / "plate" / "plate.npz")["mean"][: GRID * GRID, 2].reshape(GRID, GRID)
        scales["plate"] = float(np.median(zp[near] / z_ref[near]))
        (p.root / "scales.json").write_text(json.dumps(scales))
        v = np.array([scales[i] for i in ids])
        self._log(f"depth scale per frame {v.min():.3f}-{v.max():.3f} (sd {v.std() * 100:.1f}%), background {scales['plate']:.3f}")

    def _stage_matte(self, p: Project) -> None:
        from scipy import ndimage as ndi
        s, ids, out, t0 = p.settings, p.frame_ids(), p.dir("matte"), time.time()
        plate = np.asarray(Image.open(p.root / "plate" / "plate.png").convert("RGB")).astype(np.int16)
        H, W = plate.shape[:2]
        px, py = grid_to_pixels(W, H)
        sky = np.zeros((H, W), bool)
        if s.sky:
            sky = plate.min(-1) > s.sky
            sky[int(s.sky_rows * H):] = False
            sky = ndi.binary_dilation(sky, iterations=4)
        shares = []
        for k, i in enumerate(ids):
            img = np.asarray(Image.open(p.root / "frames" / f"f{i:04d}.png").convert("RGB")).astype(np.int16)
            m = matte(img, plate, sky, s.threshold, s.min_area)
            g = m[py][:, px]
            np.save(out / f"f{i:04d}.npy", np.packbits(g))
            shares.append(g.mean())
            self._tick(k + 1, len(ids), t0)
        p.data["people_share"] = float(np.mean(shares))
        p.save()
        self._log(f"moving pixels: {np.mean(shares) * 100:.1f}% of the frame on average")

    def _stage_export(self, p: Project) -> None:
        s, ids, t0 = p.settings, p.frame_ids(), time.time()
        exp = p.root / "export"
        frames_dir = exp / "frames"
        shutil.rmtree(frames_dir, ignore_errors=True)
        frames_dir.mkdir(parents=True)
        scales = json.loads((p.root / "scales.json").read_text())
        total_bytes, counts = 0, []
        for k, i in enumerate(ids):
            keep = np.unpackbits(np.load(p.root / "matte" / f"f{i:04d}.npy"))[: GRID * GRID].astype(bool)
            g = gaussians_to_world(np.load(p.root / "raw" / f"f{i:04d}.npz"), keep, s.step, s.splat_size,
                                   s.back_layer, 1.0 / scales[str(i)])
            total_bytes += write_spz(frames_dir / f"f{i:04d}.spz", *g)
            counts.append(len(g[0]))
            self._tick(k + 1, len(ids) + 1, t0)
        if s.background:
            g = gaussians_to_world(np.load(p.root / "plate" / "plate.npz"), None, s.background_step, s.splat_size,
                                   s.back_layer, 1.0 / scales["plate"])
            total_bytes += write_spz(frames_dir / "plate.spz", *g)
        write_viewer(p, exp)
        p.data["stats"] = {"frames": len(ids), "splats_per_frame": int(np.mean(counts)),
                           "export_mb": round(total_bytes / 1e6, 1)}
        p.save()
        self._log(f"{int(np.mean(counts))} splats per frame on average, {total_bytes / 1e6:.1f} MB of splats")


# helpers ----------------------------------------------------------------------------------------------------------
def grid_to_pixels(W: int, H: int) -> tuple[np.ndarray, np.ndarray]:
    """Source pixel under each of SHARP's 768 x 768 grid cells (cells span the image, row-major)."""
    px = np.clip(np.round((np.arange(GRID) + 0.5) / GRID * W - 0.5).astype(int), 0, W - 1)
    py = np.clip(np.round((np.arange(GRID) + 0.5) / GRID * H - 0.5).astype(int), 0, H - 1)
    return px, py


def matte(img: np.ndarray, plate: np.ndarray, sky: np.ndarray, threshold: int, min_area: float) -> np.ndarray:
    """Pixels that differ from the empty background: every blob of at least min_area of the frame, slightly grown."""
    from scipy import ndimage as ndi
    m = (np.abs(img - plate).max(-1) > threshold) & ~sky
    m = ndi.binary_opening(ndi.binary_closing(m, iterations=2), iterations=2)
    lab, n = ndi.label(m)
    if n:
        cnt = np.bincount(lab.ravel())
        cnt[0] = 0
        m = np.isin(lab, np.nonzero(cnt >= min_area * m.size)[0])
    return ndi.binary_dilation(m, iterations=2)


def _quat_to_mat(q):
    w, x, y, z = q.T
    return np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y),
                     2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x),
                     2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)], -1).reshape(-1, 3, 3)


def _mat_to_quat(m):
    w = np.sqrt(np.maximum(0, 1 + np.trace(m, axis1=1, axis2=2))) / 2
    x = np.copysign(np.sqrt(np.maximum(0, 1 + m[:, 0, 0] - m[:, 1, 1] - m[:, 2, 2])) / 2, m[:, 2, 1] - m[:, 1, 2])
    y = np.copysign(np.sqrt(np.maximum(0, 1 - m[:, 0, 0] + m[:, 1, 1] - m[:, 2, 2])) / 2, m[:, 0, 2] - m[:, 2, 0])
    z = np.copysign(np.sqrt(np.maximum(0, 1 - m[:, 0, 0] - m[:, 1, 1] + m[:, 2, 2])) / 2, m[:, 1, 0] - m[:, 0, 1])
    q = np.stack([w, x, y, z], 1)
    return q / np.linalg.norm(q, axis=1, keepdims=True)


CAM_TO_WORLD = np.diag([1.0, -1.0, -1.0])   # OpenCV camera (y down, z forward) -> viewer world (y up, camera looks down -z)


def gaussians_to_world(d, keep, step: int, size: float, back_layer: str, depth_scale: float):
    """Thin SHARP's Gaussians on the pixel grid and move them into the viewer's world.

    keep: optional bool mask over the 768 x 768 grid (both layers use it). step: keep every Nth cell. size: splat
    size relative to the gap between kept cells (the two larger axes, i.e. along the surface, are enlarged).
    back_layer: "auto" keeps layer-1 Gaussians only where they sit more than 2% behind layer 0 and folds the rest into
    layer 0's opacity (95% of layer 1 duplicates layer 0); "all" keeps both layers; "none" keeps layer 0 only.
    depth_scale: undoes SHARP's per-frame scale (scaling about the camera leaves the camera's own view unchanged).
    Returns centers, scales, quaternions (w,x,y,z), opacity, sRGB colour.
    """
    n = GRID * GRID
    cell = np.zeros((GRID, GRID), bool)
    o = step // 2
    cell[o::step, o::step] = True
    cell = cell.ravel()
    if keep is not None:
        cell &= keep
    z = d["mean"][:, 2].reshape(2, n)
    op = d["opacity"].astype(np.float64).reshape(2, n)
    dup = (z[1] - z[0]) / z[0] <= 0.02
    if back_layer == "auto":
        op[0] = np.where(dup, 1 - (1 - op[0]) * (1 - op[1]), op[0])
        sel = np.concatenate([cell, cell & ~dup])
    elif back_layer == "all":
        sel = np.concatenate([cell, cell])
    else:
        sel = np.concatenate([cell, np.zeros(n, bool)])
    m = d["mean"][sel].astype(np.float64) * depth_scale
    sc = d["scale"][sel].astype(np.float64) * depth_scale
    order = np.argsort(sc, axis=1)
    big = np.zeros_like(sc, bool)
    np.put_along_axis(big, order[:, 1:], True, axis=1)
    sc = np.where(big, sc * step * size, sc)
    q = d["quat"][sel].astype(np.float64)
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    qw = _mat_to_quat(CAM_TO_WORLD[None] @ _quat_to_mat(q))
    lin = np.clip(d["color"][sel].astype(np.float64), 0, None)
    srgb = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055)
    return m @ CAM_TO_WORLD.T, sc, qw, op.ravel()[sel], srgb


def write_viewer(p: Project, exp: Path) -> None:
    """Copy the viewer into export/ and write its manifest (camera, timing and the project's look)."""
    s = p.settings
    shutil.copy2(WEB / "viewer" / "index.html", exp / "index.html")
    shutil.copytree(WEB / "viewer" / "js", exp / "js", dirs_exist_ok=True)
    d = np.load(p.root / "plate" / "plate.npz")
    sc = json.loads((p.root / "scales.json").read_text())["plate"]
    depth = float(np.median(d["mean"][: GRID * GRID, 2])) / sc
    w, h = [int(v) for v in d["image_wh"]]
    look = {**TRAIL_LOOK, "gap": 2 / s.fps, **p.data.get("viewer", {})}
    manifest = {
        "title": p.data.get("title") or p.name,
        "fps": s.fps,
        "frames": p.frame_ids(),
        "camera": {"pos": [0, 0, 0], "look": [0, 0, -round(depth, 2)],
                   "vfov": round(2 * math.degrees(math.atan(h / 2 / s.f_px)), 2), "aspect": w / h},
        "fog": {"near": look["fogNear"], "depth": look["fogDepth"]},
        "defaults": look,
        "variants": {p.name: {"dir": "frames", "ext": "spz", "preload": True,
                              **({"plate": "frames/plate.spz"} if s.background else {})}},
    }
    (exp / "manifest.json").write_text(json.dumps(manifest))

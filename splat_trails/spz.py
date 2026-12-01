"""Write Gaussian splats as SPZ (Niantic's compressed format, version 2), which Spark loads directly.

Layout (all little-endian, then gzipped): 16-byte header, then per-attribute blocks for all points:
positions (3 x 24-bit fixed point), alpha (u8), colour (3 x u8), log-scale (3 x u8), rotation (3 x u8: x, y, z of a
unit quaternion with w >= 0). About 13 bytes per splat before gzip, against 56 for a float PLY.
"""
from __future__ import annotations

import gzip
import struct
from pathlib import Path

import numpy as np

SH_C0 = 0.28209479177387814
COLOR_SCALE = 0.15


def write_spz(path: Path, centers: np.ndarray, scales: np.ndarray, quats_wxyz: np.ndarray, opacity: np.ndarray,
              rgb_srgb: np.ndarray, fractional_bits: int = 12, antialiased: bool = True) -> int:
    """centers (N,3) m; scales (N,3) linear; quats (N,4) w,x,y,z; opacity (N,) 0-1; rgb_srgb (N,3) 0-1. Returns bytes."""
    n = len(centers)
    header = struct.pack("<IIIBBBB", 0x5053474E, 2, n, 0, fractional_bits, 1 if antialiased else 0, 0)

    fixed = np.round(centers.astype(np.float64) * (1 << fractional_bits)).astype(np.int64)
    fixed = np.clip(fixed, -(1 << 23), (1 << 23) - 1) & 0xFFFFFF
    pos = np.stack([(fixed >> s) & 0xFF for s in (0, 8, 16)], -1).astype(np.uint8)          # (N,3,3) LSB first

    alpha = np.clip(np.round(opacity * 255), 0, 255).astype(np.uint8)
    f_dc = (rgb_srgb - 0.5) / SH_C0                                                         # degree-0 SH, as in a PLY
    color = np.clip(np.round((f_dc * COLOR_SCALE + 0.5) * 255), 0, 255).astype(np.uint8)
    lscale = np.clip(np.round((np.log(np.maximum(scales, 1e-9)) + 10.0) * 16.0), 0, 255).astype(np.uint8)
    q = quats_wxyz / np.linalg.norm(quats_wxyz, axis=1, keepdims=True)
    q = np.where(q[:, :1] < 0, -q, q)
    rot = np.clip(np.round(q[:, 1:] * 127.5 + 127.5), 0, 255).astype(np.uint8)

    body = b"".join(a.tobytes() for a in (pos, alpha, color, lscale, rot))
    data = gzip.compress(header + body, compresslevel=9, mtime=0)
    Path(path).write_bytes(data)
    return len(data)

"""Simulated cameras for working without hardware.

Two kinds:
  sim:fibre  fibre-camera view: a faint fibre tip (as if lit) and a star
             wandering slowly around it.
  sim:guide  guide-camera view: a small star field with seeing jitter and
             slow drift.
If a folder of FITS files is given (--sim-folder), frames are replayed from
it instead, looping over the files in name order.
"""

from __future__ import annotations

import math
import threading
import time
from pathlib import Path

import numpy as np

from ..fits_io import read_fits
from .base import Camera, CameraInfo, ExposureAborted

W, H = 1608, 1104  # ASI432MM sensor size


def list_simulated() -> list[dict]:
    return [
        {"source": "sim:fibre", "name": "Simulator - fibre camera", "available": True},
        {"source": "sim:guide", "name": "Simulator - guide camera", "available": True},
    ]


class SimulatedCamera(Camera):
    def __init__(self, kind: str = "fibre", fits_folder: str = "", seed: int | None = None):
        self.kind = kind if kind in ("fibre", "guide") else "fibre"
        self.info = CameraInfo(f"Simulated ASI432MM ({self.kind})", W, H, 9.0, (1, 2, 4))
        self.rng = np.random.default_rng(seed)
        self.gain = 100
        self.binning = 1
        self.t0 = time.time()
        self.files = []
        self._next = 0
        if fits_folder:
            p = Path(fits_folder)
            self.files = sorted(
                f for f in p.iterdir() if f.suffix.lower() in (".fits", ".fit", ".fts")
            )
        n = 25
        self.field = np.column_stack(
            [
                self.rng.uniform(50, W - 50, n),
                self.rng.uniform(50, H - 50, n),
                self.rng.uniform(300, 8000, n),
            ]
        )
        self.fibre_xy = (812.0, 548.0)

    def configure(self, gain: int, binning: int, usb_bandwidth: int) -> None:
        self.gain = int(gain)
        self.binning = int(binning) if binning in self.info.supported_bins else 1

    # -------------------------------------------------------------- exposure
    def expose(self, exposure_s, abort, progress=None):
        start = time.time()
        while True:
            el = time.time() - start
            if abort.is_set():
                raise ExposureAborted()
            if progress:
                progress(min(el, exposure_s))
            if el >= exposure_s:
                break
            time.sleep(min(0.1, max(0.0, exposure_s - el)))
        if self.files:
            img = self._from_file()
        else:
            img = self._synthetic(exposure_s)
        b = self.binning
        if b > 1:
            h, w = img.shape[0] // b * b, img.shape[1] // b * b
            img = img[:h, :w].reshape(h // b, b, w // b, b).sum(axis=(1, 3))
        return np.clip(img, 0, 65535).astype(np.uint16)

    def _from_file(self) -> np.ndarray:
        f = self.files[self._next % len(self.files)]
        self._next += 1
        data, _ = read_fits(f)
        return np.asarray(data, dtype=np.float64)

    def _synthetic(self, exposure_s: float) -> np.ndarray:
        t = time.time() - self.t0
        g = self.gain / 100.0
        sky = 300 + 20 * exposure_s
        img = self.rng.normal(sky, 12 + 2 * math.sqrt(exposure_s), (H, W))
        scale = max(exposure_s, 0.01) * g * 4
        sigma = 2.2 + 0.4 * math.sin(t / 7)  # seeing changes
        if self.kind == "fibre":
            fx, fy = self.fibre_xy
            self._add_disk(img, fx, fy, 18, 60 * g)  # faint lit fibre tip
            sx = fx + 40 * math.sin(t / 23) + self.rng.normal(0, 1.2)
            sy = fy + 25 * math.cos(t / 31) + self.rng.normal(0, 1.2)
            self._add_star(img, sx, sy, 6000 * scale, sigma)
            self._add_star(img, 300, 820, 1500 * scale, sigma)
        else:
            dx = 6 * math.sin(t / 40) + self.rng.normal(0, 0.8)
            dy = 0.05 * t % 30 + self.rng.normal(0, 0.8)
            for x, y, f in self.field:
                self._add_star(img, x + dx, y + dy, f * scale, sigma)
        # a few hot pixels, more for long exposures
        n_hot = int(20 + 2 * exposure_s)
        ys = self.rng.integers(0, H, n_hot)
        xs = self.rng.integers(0, W, n_hot)
        img[ys, xs] += 2000
        return img

    @staticmethod
    def _add_star(img, x, y, flux, sigma):
        r = int(5 * sigma) + 1
        x0, x1 = max(int(x) - r, 0), min(int(x) + r + 1, img.shape[1])
        y0, y1 = max(int(y) - r, 0), min(int(y) + r + 1, img.shape[0])
        if x1 <= x0 or y1 <= y0:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1]
        img[y0:y1, x0:x1] += (
            flux / (2 * np.pi * sigma**2) * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma**2))
        )

    @staticmethod
    def _add_disk(img, x, y, r, level):
        y0, y1 = int(y - r - 2), int(y + r + 3)
        x0, x1 = int(x - r - 2), int(x + r + 3)
        yy, xx = np.mgrid[y0:y1, x0:x1]
        d = np.hypot(xx - x, yy - y)
        img[y0:y1, x0:x1] += level * np.clip(r + 0.5 - d, 0, 1)

    def temperature_c(self):
        return 21.5

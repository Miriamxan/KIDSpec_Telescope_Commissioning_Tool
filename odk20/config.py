"""Settings that are kept between sessions (config.json).

All image coordinates stored here are FULL-FRAME, UNBINNED sensor pixels,
so they stay valid when you change binning.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class CameraConfig:
    # Which camera to use for this role: "zwo:<index>" or "sim:<name>".
    # Empty = choose in the browser.
    source: str = ""
    exposure_s: float = 1.0
    gain: int = 100
    binning: int = 1
    # Share of USB bandwidth (40-100). With two USB3 cameras on one
    # controller, ~40-50 each avoids dropped frames.
    usb_bandwidth: int = 45
    # Arcseconds per (unbinned) pixel. 0 = unknown, offsets shown in px only.
    plate_scale_arcsec: float = 0.0
    # Remembered star / reference position (full-frame px), or None.
    star_x: float | None = None
    star_y: float | None = None
    star_box: int = 31  # centroid search box size in px


@dataclass
class FibreConfig:
    x: float | None = None  # fibre centre, full-frame px on the fibre camera
    y: float | None = None
    radius_px: float = 18.0
    locked: bool = False


@dataclass
class AppConfig:
    zwo_sdk_path: str = ""  # path to ASICamera2.dll / libASICamera2.so
    pixel_size_um: float = 9.0  # ZWO ASI432MM
    data_dir: str = "data"
    # Exposures at or above this length are saved to FITS automatically.
    autosave_min_exposure_s: float = 10.0
    # Longest preview edge sent to the browser (px).
    preview_max_px: int = 1000
    fibre: FibreConfig = field(default_factory=FibreConfig)
    cameras: dict = field(
        default_factory=lambda: {"fibre": CameraConfig(), "guide": CameraConfig()}
    )


class ConfigStore:
    """Loads and saves AppConfig as JSON, thread safe."""

    def __init__(self, path: str | os.PathLike = "config.json"):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.config = self._load()

    def _load(self) -> AppConfig:
        cfg = AppConfig()
        if not self.path.exists():
            return cfg
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        for k, v in raw.items():
            if k == "fibre":
                cfg.fibre = FibreConfig(**{**asdict(FibreConfig()), **v})
            elif k == "cameras":
                for role, c in v.items():
                    cfg.cameras[role] = CameraConfig(**{**asdict(CameraConfig()), **c})
            elif hasattr(cfg, k):
                setattr(cfg, k, v)
        return cfg

    def save(self) -> None:
        with self._lock:
            data = asdict(self.config)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    def camera(self, role: str) -> CameraConfig:
        return self.config.cameras[role]

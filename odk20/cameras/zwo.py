"""ZWO ASI cameras through the official ASI SDK, using the `zwoasi` package.

The SDK library must be installed separately (from ZWO's developer page):
  Windows: ASICamera2.dll   Linux: libASICamera2.so
Give its path in config.json ("zwo_sdk_path"), with --sdk on the command
line, or in the ZWO_ASI_LIB environment variable.

Exposures use the SDK's snapshot mode for every exposure length. This is the
SDK's recommended mode for long exposures (up to the 600 s we need) and it
lets us report progress and abort at any time.
"""

from __future__ import annotations

import os
import threading
import time

import numpy as np

from .base import Camera, CameraInfo, ExposureAborted

try:  # pragma: no cover - needs the zwoasi package
    import zwoasi as asi
except Exception:  # pragma: no cover
    asi = None

_init_lock = threading.Lock()
_initialised_with: str | None = None


def _ensure_sdk(sdk_path: str = "") -> None:
    global _initialised_with
    if asi is None:
        raise RuntimeError("Python package 'zwoasi' is not installed (pip install zwoasi)")
    path = sdk_path or os.environ.get("ZWO_ASI_LIB", "")
    with _init_lock:
        if _initialised_with is not None:
            return
        if not path:
            raise RuntimeError("ZWO SDK library path not set (zwo_sdk_path / --sdk / ZWO_ASI_LIB)")
        if not os.path.exists(path):
            raise RuntimeError(f"ZWO SDK library not found at {path}")
        asi.init(path)
        _initialised_with = path


def list_zwo(sdk_path: str = "") -> list[dict]:
    _ensure_sdk(sdk_path)
    names = asi.list_cameras()
    return [
        {"source": f"zwo:{i}", "name": f"#{i} {name}", "available": True}
        for i, name in enumerate(names)
    ]


class ZwoCamera(Camera):  # pragma: no cover - needs hardware
    def __init__(self, index: int, sdk_path: str = ""):
        _ensure_sdk(sdk_path)
        if index >= asi.get_num_cameras():
            raise RuntimeError(f"ZWO camera #{index} not found")
        self.cam = asi.Camera(index)
        p = self.cam.get_camera_property()
        controls = self.cam.get_controls()
        gain = controls.get("Gain", {})
        exp = controls.get("Exposure", {})
        bins = tuple(b for b in p.get("SupportedBins", [1, 2]) if b)
        self.info = CameraInfo(
            name=f"#{index} {p['Name']}",
            width=int(p["MaxWidth"]),
            height=int(p["MaxHeight"]),
            pixel_size_um=float(p.get("PixelSize", 9.0)),
            supported_bins=bins or (1,),
            gain_min=int(gain.get("MinValue", 0)),
            gain_max=int(gain.get("MaxValue", 500)),
            exposure_max_s=float(exp.get("MaxValue", 2_000_000_000)) / 1e6,
        )
        self.binning = 1
        # 16-bit raw data, full frame
        self.cam.set_control_value(asi.ASI_HIGH_SPEED_MODE, 0)
        self._set_roi(1)

    def _set_roi(self, binning: int) -> None:
        w = self.info.width // binning
        h = self.info.height // binning
        w -= w % 8  # SDK requires width multiple of 8, height multiple of 2
        h -= h % 2
        self.cam.set_roi(0, 0, w, h, binning, asi.ASI_IMG_RAW16)
        self.binning = binning

    def configure(self, gain: int, binning: int, usb_bandwidth: int) -> None:
        gain = int(min(max(gain, self.info.gain_min), self.info.gain_max))
        self.cam.set_control_value(asi.ASI_GAIN, gain)
        bw = int(min(max(usb_bandwidth, 40), 100))
        self.cam.set_control_value(asi.ASI_BANDWIDTHOVERLOAD, bw)
        binning = int(binning) if int(binning) in self.info.supported_bins else 1
        if binning != self.binning:
            self._set_roi(binning)

    def expose(self, exposure_s, abort, progress=None):
        exposure_s = float(min(max(exposure_s, 32e-6), self.info.exposure_max_s))
        self.cam.set_control_value(asi.ASI_EXPOSURE, int(exposure_s * 1e6))
        try:
            self.cam.stop_exposure()
        except Exception:
            pass
        self.cam.start_exposure()
        start = time.time()
        # readout + USB transfer can take a few seconds after the exposure
        deadline = start + exposure_s + 30
        while True:
            if abort.is_set():
                self.cam.stop_exposure()
                raise ExposureAborted()
            status = self.cam.get_exposure_status()
            el = time.time() - start
            if progress:
                progress(min(el, exposure_s))
            if status == asi.ASI_EXP_SUCCESS:
                break
            if status == asi.ASI_EXP_FAILED:
                raise RuntimeError("Exposure failed (camera reported ASI_EXP_FAILED)")
            if time.time() > deadline:
                self.cam.stop_exposure()
                raise RuntimeError("Exposure timed out")
            time.sleep(0.05 if exposure_s < 1 else 0.2)
        buf = self.cam.get_data_after_exposure()
        x0, y0, w, h = self.cam.get_roi()
        return np.frombuffer(buf, dtype=np.uint16).reshape(h, w).copy()

    def temperature_c(self):
        try:
            return self.cam.get_control_value(asi.ASI_TEMPERATURE)[0] / 10.0
        except Exception:
            return None

    def close(self) -> None:
        try:
            self.cam.stop_exposure()
        except Exception:
            pass
        try:
            self.cam.close()
        except Exception:
            pass

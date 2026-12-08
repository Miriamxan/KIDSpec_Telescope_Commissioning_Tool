"""One background thread per camera role (fibre / guide).

The worker exposes in a loop while live view is on, keeps the latest frame,
measures the selected star, and saves FITS files. The web server only reads
its state, so a 600 s exposure on one camera never blocks the other.
"""

from __future__ import annotations

import collections
import io
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image

from . import __version__
from .analysis import background, measure_star, preview_stretch
from .cameras import Camera, ExposureAborted, open_camera
from .config import ConfigStore
from .fits_io import write_fits


class CameraWorker:
    def __init__(self, role: str, store: ConfigStore, sim_folder: str = ""):
        self.role = role
        self.store = store
        self.sim_folder = sim_folder
        self.camera: Camera | None = None
        self.source = ""
        self._lock = threading.RLock()
        self._abort = threading.Event()
        self._stop_live = threading.Event()
        self._thread: threading.Thread | None = None
        self._single_shot = False

        self.state = "disconnected"  # disconnected | idle | exposing | error
        self.message = ""
        self.exposure_started = 0.0
        self.exposure_elapsed = 0.0
        self.exposure_total = 0.0

        self.frame: np.ndarray | None = None  # binned uint16 image
        self.frame_binning = 1
        self.frame_seq = 0
        self.frame_time = ""
        self.frame_exposure = 0.0
        self.frame_gain = 0
        self.preview_jpeg: bytes | None = None
        self.preview_factor = 1  # full-frame px per preview px
        self.last_saved = ""
        self.measurement: dict | None = None
        self.history = collections.deque(maxlen=600)  # (t, x, y, fwhm)
        self.reference: tuple[float, float] | None = None

    # ------------------------------------------------------------ helpers
    @property
    def cfg(self):
        return self.store.camera(self.role)

    def _err(self, msg: str) -> None:
        self.state = "error"
        self.message = msg

    # ------------------------------------------------------------ control
    def connect(self, source: str) -> None:
        self.disconnect()
        with self._lock:
            cfg = self.store.config
            cam = open_camera(source, cfg.zwo_sdk_path, self.sim_folder)
            self.camera = cam
            self.source = source
            self.cfg.source = source
            self.apply_settings()
            self.state = "idle"
            self.message = f"Connected: {cam.info.name}"
            self.store.save()

    def disconnect(self) -> None:
        self.abort()  # outside the lock: stops a running exposure first
        with self._lock:
            if self.camera is not None:
                self.camera.close()
            self.camera = None
            self.state = "disconnected"
            self.message = ""

    def apply_settings(self) -> None:
        if self.camera is None:
            return
        c = self.cfg
        self.camera.configure(c.gain, c.binning, c.usb_bandwidth)

    def update_settings(self, **kw) -> None:
        c = self.cfg
        for k, v in kw.items():
            if v is None or not hasattr(c, k):
                continue
            setattr(c, k, type(getattr(c, k))(v) if getattr(c, k) is not None else v)
        self.store.save()
        # Gain / binning are applied before the next exposure by the loop.

    def start_live(self, single: bool = False) -> None:
        if self.camera is None:
            raise RuntimeError("Camera not connected")
        if self._thread and self._thread.is_alive():
            return
        self._abort.clear()
        self._stop_live.clear()
        self._single_shot = single
        self._thread = threading.Thread(target=self._loop, name=f"cam-{self.role}", daemon=True)
        self._thread.start()

    def stop_live(self, wait: bool = False) -> None:
        """Finish the current exposure, then stop."""
        self._stop_live.set()
        if wait:
            self.abort()

    def abort(self) -> None:
        """Stop immediately, discarding the exposure in progress."""
        self._stop_live.set()
        self._abort.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=10)

    @property
    def live(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._single_shot)

    # --------------------------------------------------------------- loop
    def _loop(self) -> None:
        try:
            while not self._stop_live.is_set():
                c = self.cfg
                cam = self.camera
                if cam is None:
                    break
                # The camera is only used from this thread while live, so no
                # lock is held during the (possibly 600 s) exposure.
                cam.configure(c.gain, c.binning, c.usb_bandwidth)
                exp = float(c.exposure_s)
                gain, binning = c.gain, c.binning
                self.state = "exposing"
                self.message = ""
                self.exposure_total = exp
                self.exposure_started = time.time()
                self.exposure_elapsed = 0.0

                def prog(el):
                    self.exposure_elapsed = el

                img = cam.expose(exp, self._abort, prog)
                self._new_frame(img, exp, gain, binning)
                if self._single_shot:
                    break
        except ExposureAborted:
            self.message = "Exposure aborted"
        except Exception as exc:  # keep the server alive, show the error
            traceback.print_exc()
            self._err(f"{type(exc).__name__}: {exc}")
            return
        finally:
            self._single_shot = False
        if self.state != "error":
            self.state = "idle" if self.camera is not None else "disconnected"

    def _new_frame(self, img: np.ndarray, exp: float, gain: int, binning: int) -> None:
        now = datetime.now(timezone.utc)
        prev, factor = preview_stretch(img, max_px=self.store.config.preview_max_px)
        buf = io.BytesIO()
        Image.fromarray(prev).save(buf, format="JPEG", quality=85)
        with self._lock:
            self.frame = img
            self.frame_binning = binning
            self.frame_exposure = exp
            self.frame_gain = gain
            self.frame_time = now.isoformat(timespec="milliseconds").replace("+00:00", "")
            self.preview_jpeg = buf.getvalue()
            self.preview_factor = factor * binning
            self.frame_seq += 1
        self._measure()
        if exp >= self.store.config.autosave_min_exposure_s:
            try:
                self.save_fits(tag="auto")
            except Exception as exc:
                self.message = f"Autosave failed: {exc}"

    # --------------------------------------------------------- measuring
    def set_star(self, x: float | None, y: float | None) -> None:
        """Set (full-frame px) or clear the star to track."""
        c = self.cfg
        c.star_x, c.star_y = x, y
        self.history.clear()
        self.reference = None
        self.store.save()
        self._measure()

    def set_reference(self) -> None:
        m = self.measurement
        if m and m.get("ok"):
            self.reference = (m["x"], m["y"])
            self.history.clear()

    def _measure(self) -> None:
        c = self.cfg
        frame = self.frame
        if frame is None or c.star_x is None or c.star_y is None:
            self.measurement = None
            return
        b = self.frame_binning
        bg = background(frame)
        m = measure_star(frame, c.star_x / b, c.star_y / b, box=max(7, c.star_box // b), bg=bg)
        x, y = m.x * b + (b - 1) / 2, m.y * b + (b - 1) / 2  # back to full-frame px
        result = {
            "ok": m.ok,
            "x": x,
            "y": y,
            "fwhm_px": m.fwhm_px * b if m.fwhm_px == m.fwhm_px else None,
            "peak": m.peak,
            "snr": m.snr,
            "saturated": bool(frame.max() >= 65000),
        }
        if m.ok:
            # follow the star so slow drifts stay inside the box
            c.star_x, c.star_y = x, y
            t = time.time()
            ref = self.reference or (x, y)
            if self.reference is None:
                self.reference = ref
            self.history.append((t, x - ref[0], y - ref[1], result["fwhm_px"]))
        fib = self.store.config.fibre
        if self.role == "fibre" and fib.x is not None and m.ok:
            dx, dy = x - fib.x, y - fib.y
            result["fibre_dx"] = dx
            result["fibre_dy"] = dy
            result["fibre_dist"] = float(np.hypot(dx, dy))
            result["inside_fibre"] = bool(np.hypot(dx, dy) <= fib.radius_px)
        self.measurement = result

    # ------------------------------------------------------------ saving
    def save_fits(self, tag: str = "") -> str:
        with self._lock:
            frame = self.frame
            if frame is None:
                raise RuntimeError("No image to save yet")
            cfg = self.store.config
            c = self.cfg
            info = self.camera.info if self.camera else None
            t = self.frame_time or datetime.now(timezone.utc).isoformat()
            stamp = t.replace(":", "").replace("-", "").replace(".", "_")[:20]
            day = t[:10]
            name = f"{self.role}_{stamp}{('_' + tag) if tag else ''}.fits"
            path = Path(cfg.data_dir) / day / name
            m = self.measurement or {}
            fib = cfg.fibre
            header = {
                "ORIGIN": "ODK20 Commissioning Tool",
                "SWVER": __version__,
                "INSTRUME": info.name if info else "",
                "CAMROLE": (self.role, "fibre or guide camera"),
                "CAMSRC": self.source,
                "DATE-OBS": (t, "UTC end of exposure"),
                "EXPTIME": (float(self.frame_exposure), "s"),
                "GAIN": int(self.frame_gain),
                "XBINNING": int(self.frame_binning),
                "YBINNING": int(self.frame_binning),
                "XPIXSZ": ((info.pixel_size_um if info else cfg.pixel_size_um) * self.frame_binning, "um"),
                "CCD-TEMP": self.camera.temperature_c() if self.camera else None,
                "PLTSCALE": (c.plate_scale_arcsec or None, "arcsec per unbinned px"),
                "STARX": (m.get("x"), "full-frame px, 0-based"),
                "STARY": (m.get("y"), "full-frame px, 0-based"),
                "STARFWHM": (m.get("fwhm_px"), "full-frame px"),
            }
            if self.role == "fibre":
                header.update(
                    {
                        "FIBREX": (fib.x, "full-frame px, 0-based"),
                        "FIBREY": (fib.y, "full-frame px, 0-based"),
                        "FIBRER": (fib.radius_px, "full-frame px"),
                    }
                )
            write_fits(path, frame, header)
            self.last_saved = str(path)
            self.message = f"Saved {path.name}"
            return str(path)

    # ------------------------------------------------------------ status
    def status(self) -> dict:
        info = self.camera.info if self.camera else None
        c = self.cfg
        return {
            "role": self.role,
            "state": self.state,
            "live": self.live,
            "message": self.message,
            "source": self.source,
            "camera": info.name if info else None,
            "sensor": [info.width, info.height] if info else None,
            "bins": list(info.supported_bins) if info else [1],
            "gain_range": [info.gain_min, info.gain_max] if info else [0, 500],
            "exposure": {
                "total": self.exposure_total,
                "elapsed": self.exposure_elapsed,
            },
            "settings": {
                "exposure_s": c.exposure_s,
                "gain": c.gain,
                "binning": c.binning,
                "usb_bandwidth": c.usb_bandwidth,
                "plate_scale_arcsec": c.plate_scale_arcsec,
                "star_box": c.star_box,
            },
            "star": None if c.star_x is None else [c.star_x, c.star_y],
            "frame": {
                "seq": self.frame_seq,
                "time": self.frame_time,
                "exposure": self.frame_exposure,
                "binning": self.frame_binning,
                "preview_factor": self.preview_factor,
            },
            "measurement": self.measurement,
            "reference": self.reference,
            "history": [list(h) for h in list(self.history)[-300:]],
            "last_saved": self.last_saved,
        }

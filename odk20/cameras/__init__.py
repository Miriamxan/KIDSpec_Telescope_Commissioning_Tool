"""Camera back ends. Every camera returns full-sensor uint16 frames."""

from __future__ import annotations

from .base import Camera, CameraInfo, ExposureAborted
from .simulated import SimulatedCamera, list_simulated
from . import zwo


def list_cameras(sdk_path: str = "") -> list[dict]:
    """All cameras that can be opened: real ZWO ones first, then simulators."""
    found = []
    try:
        found += zwo.list_zwo(sdk_path)
    except Exception as exc:  # SDK missing etc. Still offer simulators.
        found.append({"source": "", "name": f"ZWO SDK not available: {exc}", "available": False})
    found += list_simulated()
    return found


def open_camera(source: str, sdk_path: str = "", sim_folder: str = "") -> Camera:
    kind, _, ident = source.partition(":")
    if kind == "zwo":
        return zwo.ZwoCamera(int(ident), sdk_path)
    if kind == "sim":
        return SimulatedCamera(ident or "fibre", fits_folder=sim_folder)
    raise ValueError(f"Unknown camera source '{source}'")


__all__ = [
    "Camera",
    "CameraInfo",
    "ExposureAborted",
    "SimulatedCamera",
    "list_cameras",
    "open_camera",
]

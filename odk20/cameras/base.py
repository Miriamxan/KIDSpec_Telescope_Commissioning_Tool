from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

import numpy as np


class ExposureAborted(Exception):
    """Raised by Camera.expose when the abort event is set."""


@dataclass
class CameraInfo:
    name: str
    width: int  # full sensor, unbinned
    height: int
    pixel_size_um: float
    supported_bins: tuple[int, ...] = (1, 2)
    gain_min: int = 0
    gain_max: int = 500
    exposure_max_s: float = 2000.0


ProgressFn = Callable[[float], None]  # elapsed seconds


class Camera(ABC):
    """One camera. Not thread safe: use from a single worker thread."""

    info: CameraInfo

    @abstractmethod
    def configure(self, gain: int, binning: int, usb_bandwidth: int) -> None:
        ...

    @abstractmethod
    def expose(
        self, exposure_s: float, abort: threading.Event, progress: ProgressFn | None = None
    ) -> np.ndarray:
        """Take one exposure and return a uint16 image (binned size).

        Must check ``abort`` regularly and raise ExposureAborted if set.
        """

    def temperature_c(self) -> float | None:
        return None

    def close(self) -> None:
        pass

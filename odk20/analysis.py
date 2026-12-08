"""Image measurements: background, star centroid, FWHM, fibre detection.

Pure NumPy so it runs everywhere. Coordinates are (x, y) in pixels of the
image passed in, with (0, 0) at the centre of the first pixel.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class StarMeasurement:
    x: float
    y: float
    fwhm_px: float
    peak: float  # background-subtracted peak
    flux: float  # background-subtracted sum in the box
    snr: float
    ok: bool


@dataclass
class FibreDetection:
    x: float
    y: float
    radius_px: float
    ok: bool


def background(image: np.ndarray, iters: int = 3) -> tuple[float, float]:
    """Sigma-clipped median and standard deviation."""
    data = np.asarray(image, dtype=np.float64).ravel()
    if data.size > 400_000:  # subsample large frames for speed
        data = data[:: data.size // 400_000 + 1]
    med, std = float(np.median(data)), float(np.std(data))
    for _ in range(iters):
        keep = np.abs(data - med) < 3 * std
        if keep.sum() < 10:
            break
        data = data[keep]
        med, std = float(np.median(data)), float(np.std(data))
    return med, max(std, 1e-6)


def _cutout(image: np.ndarray, x: float, y: float, box: int):
    h, w = image.shape
    half = box // 2
    x0 = int(round(x)) - half
    y0 = int(round(y)) - half
    x0c, y0c = max(x0, 0), max(y0, 0)
    x1c, y1c = min(x0 + box, w), min(y0 + box, h)
    if x1c <= x0c or y1c <= y0c:
        return None, 0, 0
    return np.asarray(image[y0c:y1c, x0c:x1c], dtype=np.float64), x0c, y0c


def measure_star(
    image: np.ndarray,
    x: float,
    y: float,
    box: int = 31,
    bg: tuple[float, float] | None = None,
    iterations: int = 3,
) -> StarMeasurement:
    """Find the star near (x, y) and measure centroid and FWHM.

    Starts at the brightest pixel in the box, then iterates an intensity
    weighted centroid of background-subtracted pixels above 3 sigma.
    FWHM comes from the second moments (Gaussian equivalent).
    """
    box = max(int(box) | 1, 7)
    med, std = bg if bg is not None else background(image)
    cut, x0, y0 = _cutout(image, x, y, box)
    if cut is None:
        return StarMeasurement(x, y, float("nan"), 0, 0, 0, False)
    sub = cut - med
    # 3x3 smoothing before taking the maximum, so single hot pixels and
    # cosmic rays don't win over a real star
    sm = _box3(sub)
    iy, ix = np.unravel_index(np.argmax(sm), sm.shape)
    cx, cy = x0 + ix, y0 + iy
    peak = float(sub[iy, ix])
    for _ in range(iterations):
        cut, x0, y0 = _cutout(image, cx, cy, box)
        if cut is None:
            break
        sub = cut - med
        w = np.where(sub > 3 * std, sub, 0.0)
        tot = w.sum()
        if tot <= 0:
            break
        yy, xx = np.mgrid[0 : sub.shape[0], 0 : sub.shape[1]]
        cx = x0 + float((w * xx).sum() / tot)
        cy = y0 + float((w * yy).sum() / tot)
    cut, x0, y0 = _cutout(image, cx, cy, box)
    sub = cut - med
    w = np.where(sub > 3 * std, sub, 0.0)
    tot = float(w.sum())
    n_above = int((w > 0).sum())
    # a real star covers several pixels; a hot pixel covers one
    ok = peak > 5 * std and tot > 0 and n_above >= 4
    fwhm = float("nan")
    if tot > 0:
        yy, xx = np.mgrid[0 : sub.shape[0], 0 : sub.shape[1]]
        dx = xx + x0 - cx
        dy = yy + y0 - cy
        var = float((w * (dx**2 + dy**2)).sum() / tot) / 2.0  # per axis
        if var > 0:
            # Thresholding clips the wings; correct for a 2-D Gaussian
            # truncated at 3 sigma of the noise is small, keep simple.
            fwhm = 2.3548 * np.sqrt(var)
    flux = float(np.clip(sub, 0, None).sum())
    npix = sub.size
    snr = flux / np.sqrt(flux + npix * std**2) if flux > 0 else 0.0
    return StarMeasurement(float(cx), float(cy), fwhm, peak, flux, float(snr), bool(ok))


def _box3(a: np.ndarray) -> np.ndarray:
    p = np.pad(a, 1, mode="edge")
    h, w = a.shape
    return sum(p[dy : dy + h, dx : dx + w] for dy in range(3) for dx in range(3)) / 9.0


def find_brightest(image: np.ndarray, smooth: int = 3) -> tuple[float, float]:
    """Location of the brightest (lightly smoothed) source in the image."""
    img = np.asarray(image, dtype=np.float32)
    if smooth > 1:
        k = smooth
        pad = np.pad(img, k // 2, mode="edge")
        acc = np.zeros_like(img)
        for dy in range(k):
            for dx in range(k):
                acc += pad[dy : dy + img.shape[0], dx : dx + img.shape[1]]
        img = acc
    iy, ix = np.unravel_index(np.argmax(img), img.shape)
    return float(ix), float(iy)


def detect_fibre(image: np.ndarray, nsigma: float = 5.0) -> FibreDetection:
    """Find a back-illuminated fibre tip: the largest bright blob.

    Returns its flux-weighted centre and the radius of a circle with the
    same area as the pixels above the threshold.
    """
    img = np.asarray(image, dtype=np.float64)
    med, std = background(img)
    bx, by = find_brightest(img, smooth=5)
    peak = img[int(by), int(bx)] - med
    if peak < nsigma * std:
        return FibreDetection(bx, by, 0.0, False)
    thresh = med + max(nsigma * std, 0.5 * peak)
    mask = img > thresh
    # keep only the connected region around the brightest point (flood fill)
    region = np.zeros_like(mask)
    stack = [(int(by), int(bx))]
    h, w = mask.shape
    count = 0
    while stack and count < 2_000_000:
        y, x = stack.pop()
        if y < 0 or x < 0 or y >= h or x >= w or region[y, x] or not mask[y, x]:
            continue
        region[y, x] = True
        count += 1
        stack.extend(((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)))
    area = region.sum()
    if area < 3:
        return FibreDetection(bx, by, 0.0, False)
    wts = np.where(region, img - med, 0.0)
    yy, xx = np.nonzero(region)
    ww = wts[yy, xx]
    cx = float((ww * xx).sum() / ww.sum())
    cy = float((ww * yy).sum() / ww.sum())
    return FibreDetection(cx, cy, float(np.sqrt(area / np.pi)), True)


def preview_stretch(
    image: np.ndarray, low_pct: float = 0.5, high_pct: float = 99.8, max_px: int = 1000
) -> tuple[np.ndarray, int]:
    """8-bit display image (percentile stretch, block-averaged down).

    Returns (uint8 image, factor) where factor is how many image pixels one
    preview pixel covers.
    """
    img = np.asarray(image, dtype=np.float32)
    factor = max(1, int(np.ceil(max(img.shape) / max_px)))
    if factor > 1:
        h = img.shape[0] // factor * factor
        w = img.shape[1] // factor * factor
        img = img[:h, :w].reshape(h // factor, factor, w // factor, factor).mean(axis=(1, 3))
    sample = img[:: max(1, img.shape[0] // 300), :: max(1, img.shape[1] // 300)]
    lo, hi = np.percentile(sample, [low_pct, high_pct])
    if hi <= lo:
        hi = lo + 1
    out = np.clip((img - lo) / (hi - lo), 0, 1)
    out = np.sqrt(out)  # gentle non-linear stretch, shows faint stars
    return (out * 255).astype(np.uint8), factor

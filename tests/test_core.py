import threading
import time

import numpy as np
import pytest

from odk20.analysis import detect_fibre, measure_star, preview_stretch
from odk20.cameras import ExposureAborted, SimulatedCamera
from odk20.config import ConfigStore
from odk20.fits_io import read_fits, write_fits
from odk20.worker import CameraWorker


def gaussian_image(x, y, sigma=2.5, flux=50000, shape=(200, 300), noise=5.0, seed=1):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0 : shape[0], 0 : shape[1]]
    img = 500 + rng.normal(0, noise, shape)
    img += flux / (2 * np.pi * sigma**2) * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma**2))
    return img


def test_centroid_subpixel_and_fwhm():
    img = gaussian_image(120.3, 80.7, sigma=2.5)
    m = measure_star(img, 118, 83, box=31)
    assert m.ok
    assert abs(m.x - 120.3) < 0.05
    assert abs(m.y - 80.7) < 0.05
    # thresholding at 3 sigma clips the wings a little
    assert m.fwhm_px == pytest.approx(2.3548 * 2.5, rel=0.12)


def test_hot_pixel_is_not_a_star():
    img = gaussian_image(20, 20, flux=0)
    img[100, 150] += 5000
    m = measure_star(img, 150, 100, box=21)
    assert not m.ok


def test_centroid_reports_missing_star():
    img = gaussian_image(20, 20, flux=0)
    m = measure_star(img, 150, 100, box=21)
    assert not m.ok


def test_detect_fibre_disk():
    yy, xx = np.mgrid[0:300, 0:400]
    img = 400 + np.random.default_rng(0).normal(0, 5, (300, 400))
    img[np.hypot(xx - 210.0, yy - 140.0) <= 18] += 3000
    d = detect_fibre(img)
    assert d.ok
    assert abs(d.x - 210) < 0.3 and abs(d.y - 140) < 0.3
    assert d.radius_px == pytest.approx(18, abs=0.7)


def test_fits_roundtrip_uint16(tmp_path):
    data = (np.arange(6 * 8, dtype=np.uint16) * 1000).reshape(6, 8)
    p = write_fits(tmp_path / "a.fits", data, {"EXPTIME": (600.0, "s"), "CAMROLE": "fibre", "FIBREX": None})
    back, hdr = read_fits(p)
    assert np.array_equal(back.astype(np.uint16), data)
    assert float(hdr["EXPTIME"]) == 600.0
    assert hdr["CAMROLE"] == "fibre"


def test_preview_downsamples():
    img = np.random.default_rng(0).integers(0, 1000, (1104, 1608)).astype(np.uint16)
    prev, factor = preview_stretch(img, max_px=1000)
    assert factor == 2 and prev.shape == (552, 804) and prev.dtype == np.uint8


def test_simulated_abort_long_exposure():
    cam = SimulatedCamera("fibre", seed=0)
    abort = threading.Event()
    threading.Timer(0.3, abort.set).start()
    t = time.time()
    with pytest.raises(ExposureAborted):
        cam.expose(600, abort)
    assert time.time() - t < 2


def test_worker_tracks_star_inside_fibre(tmp_path):
    store = ConfigStore(tmp_path / "config.json")
    store.config.data_dir = str(tmp_path / "data")
    store.config.autosave_min_exposure_s = 0.05
    w = CameraWorker("fibre", store)
    w.connect("sim:fibre")
    w.update_settings(exposure_s=1.0)
    w.start_live(single=True)
    w._thread.join(5)
    assert w.frame is not None and w.frame.shape == (1104, 1608)
    # autosaved because exposure >= autosave_min_exposure_s
    assert w.last_saved.endswith("_auto.fits")
    # star is near the simulated fibre; select it from the brightest pixel
    from odk20.analysis import find_brightest

    x, y = find_brightest(w.frame)
    store.config.fibre.x, store.config.fibre.y, store.config.fibre.radius_px = 812.0, 548.0, 200.0
    w.set_star(x, y)
    m = w.measurement
    assert m["ok"] and "fibre_dist" in m and m["inside_fibre"]
    path = w.save_fits()
    data, hdr = read_fits(path)
    assert float(hdr["FIBREX"]) == 812.0
    w.disconnect()


def test_binning_keeps_full_frame_coordinates(tmp_path):
    store = ConfigStore(tmp_path / "config.json")
    store.config.autosave_min_exposure_s = 1e9
    w = CameraWorker("guide", store)
    w.connect("sim:guide")
    w.update_settings(exposure_s=1.0, binning=2)
    w.start_live(single=True)
    w._thread.join(5)
    assert w.frame.shape == (552, 804)
    from odk20.analysis import find_brightest

    bx, by = find_brightest(w.frame)
    w.set_star(bx * 2 + 0.5, by * 2 + 0.5)
    m = w.measurement
    assert m["ok"]
    assert abs(m["x"] - (bx * 2 + 0.5)) < 3 and abs(m["y"] - (by * 2 + 0.5)) < 3
    w.disconnect()

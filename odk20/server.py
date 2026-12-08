"""Web server: JSON API + the browser interface.

Everything runs on the computer the cameras are plugged into. Open
http://localhost:8000 there, or http://<computer-name>:8000 from another
machine on the network if started with --host 0.0.0.0.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import ROLES, __version__
from .analysis import detect_fibre
from .cameras import list_cameras
from .config import ConfigStore
from .worker import CameraWorker

WEB = Path(__file__).parent / "web"


def create_app(store: ConfigStore, sim_folder: str = "") -> Starlette:
    workers = {r: CameraWorker(r, store, sim_folder) for r in ROLES}

    def worker(request: Request) -> CameraWorker:
        role = request.path_params["role"]
        if role not in workers:
            raise ValueError(f"Unknown camera role '{role}'")
        return workers[role]

    async def body(request: Request) -> dict:
        try:
            return await request.json()
        except Exception:
            return {}

    def ok(**extra):
        return JSONResponse({"ok": True, **extra})

    def fail(exc: Exception, code: int = 400):
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=code)

    # ------------------------------------------------------------ routes
    async def index(request):
        return FileResponse(WEB / "index.html")

    async def state(request):
        cfg = store.config
        fib = cfg.fibre
        return JSONResponse(
            {
                "version": __version__,
                "pixel_size_um": cfg.pixel_size_um,
                "data_dir": str(Path(cfg.data_dir).resolve()),
                "autosave_min_exposure_s": cfg.autosave_min_exposure_s,
                "fibre": {"x": fib.x, "y": fib.y, "radius_px": fib.radius_px, "locked": fib.locked},
                "cameras": {r: w.status() for r, w in workers.items()},
            }
        )

    async def cameras(request):
        return JSONResponse({"cameras": list_cameras(store.config.zwo_sdk_path)})

    async def connect(request):
        w = worker(request)
        data = await body(request)
        try:
            other = [x for r, x in workers.items() if x is not w and x.source == data.get("source")]
            if other and not data.get("source", "").startswith("sim:"):
                raise RuntimeError(f"That camera is already used as the {other[0].role} camera")
            w.connect(data["source"])
            return ok()
        except Exception as exc:
            return fail(exc)

    async def disconnect(request):
        worker(request).disconnect()
        return ok()

    async def settings(request):
        w = worker(request)
        data = await body(request)
        allowed = {"exposure_s", "gain", "binning", "usb_bandwidth", "plate_scale_arcsec", "star_box"}
        try:
            w.update_settings(**{k: v for k, v in data.items() if k in allowed})
            return ok()
        except Exception as exc:
            return fail(exc)

    async def start(request):
        try:
            worker(request).start_live()
            return ok()
        except Exception as exc:
            return fail(exc)

    async def snap(request):
        try:
            worker(request).start_live(single=True)
            return ok()
        except Exception as exc:
            return fail(exc)

    async def stop(request):
        worker(request).stop_live()
        return ok()

    async def abort(request):
        worker(request).abort()
        return ok()

    async def save(request):
        try:
            return ok(path=worker(request).save_fits())
        except Exception as exc:
            return fail(exc)

    async def star(request):
        w = worker(request)
        data = await body(request)
        if data.get("clear"):
            w.set_star(None, None)
        else:
            w.set_star(float(data["x"]), float(data["y"]))
        return ok()

    async def reference(request):
        worker(request).set_reference()
        return ok()

    async def preview(request):
        w = worker(request)
        jpeg = w.preview_jpeg
        if jpeg is None:
            return Response(status_code=204)
        return Response(
            jpeg,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store", "X-Frame-Seq": str(w.frame_seq)},
        )

    async def fibre(request):
        data = await body(request)
        fib = store.config.fibre
        if "locked" in data:
            fib.locked = bool(data["locked"])
        if not fib.locked or data.get("force"):
            if data.get("x") is not None:
                fib.x = float(data["x"])
            if data.get("y") is not None:
                fib.y = float(data["y"])
        if data.get("radius_px") is not None:
            fib.radius_px = max(1.0, float(data["radius_px"]))
        store.save()
        workers["fibre"]._measure()
        return ok()

    async def fibre_detect(request):
        w = workers["fibre"]
        fib = store.config.fibre
        if w.frame is None:
            return fail(RuntimeError("Take an image with the fibre lit first"))
        if fib.locked:
            return fail(RuntimeError("Fibre position is locked. Unlock it first."))
        d = detect_fibre(w.frame)
        if not d.ok:
            return fail(RuntimeError("No bright fibre found in the last fibre-camera image"))
        b = w.frame_binning
        fib.x, fib.y = d.x * b + (b - 1) / 2, d.y * b + (b - 1) / 2
        fib.radius_px = d.radius_px * b
        store.save()
        w._measure()
        return ok(x=fib.x, y=fib.y, radius_px=fib.radius_px)

    routes = [
        Route("/", index),
        Route("/api/state", state),
        Route("/api/cameras", cameras),
        Route("/api/fibre", fibre, methods=["POST"]),
        Route("/api/fibre/detect", fibre_detect, methods=["POST"]),
        Route("/api/{role}/connect", connect, methods=["POST"]),
        Route("/api/{role}/disconnect", disconnect, methods=["POST"]),
        Route("/api/{role}/settings", settings, methods=["POST"]),
        Route("/api/{role}/start", start, methods=["POST"]),
        Route("/api/{role}/snap", snap, methods=["POST"]),
        Route("/api/{role}/stop", stop, methods=["POST"]),
        Route("/api/{role}/abort", abort, methods=["POST"]),
        Route("/api/{role}/save", save, methods=["POST"]),
        Route("/api/{role}/star", star, methods=["POST"]),
        Route("/api/{role}/reference", reference, methods=["POST"]),
        Route("/api/{role}/preview.jpg", preview),
        Mount("/static", StaticFiles(directory=WEB), name="static"),
    ]

    @contextlib.asynccontextmanager
    async def lifespan(app):
        yield
        for w in workers.values():
            w.disconnect()

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.workers = workers
    return app

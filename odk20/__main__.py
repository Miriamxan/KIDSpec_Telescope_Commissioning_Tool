"""Start the ODK20 Commissioning Tool.

    python -m odk20                    # http://localhost:8000
    python -m odk20 --sdk "C:\\ZWO\\ASICamera2.dll"
    python -m odk20 --host 0.0.0.0     # reachable from other computers
    python -m odk20 --sim-folder D:\\old_fits   # simulators replay FITS files
"""

from __future__ import annotations

import argparse
import webbrowser
import threading

import uvicorn

from .config import ConfigStore
from .server import create_app


def main() -> None:
    p = argparse.ArgumentParser(prog="odk20", description="ODK20 Commissioning Tool")
    p.add_argument("--config", default="config.json", help="settings file (default: config.json)")
    p.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to allow other computers")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--sdk", default="", help="path to ASICamera2.dll / libASICamera2.so")
    p.add_argument("--sim-folder", default="", help="FITS folder for the simulated cameras")
    p.add_argument("--data-dir", default="", help="where FITS files are saved")
    p.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = p.parse_args()

    store = ConfigStore(args.config)
    if args.sdk:
        store.config.zwo_sdk_path = args.sdk
    if args.data_dir:
        store.config.data_dir = args.data_dir
    store.save()

    app = create_app(store, sim_folder=args.sim_folder)
    url = f"http://{'localhost' if args.host in ('127.0.0.1', '0.0.0.0') else args.host}:{args.port}"
    print(f"\n  ODK20 Commissioning Tool running at {url}\n  Press Ctrl+C to stop.\n")
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

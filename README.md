# KIDSpec Telescope Commissioning Tool (ODK20)

A browser-based tool for commissioning the KIDSpec fibre injection on the ODK20 telescope.
It runs two ZWO ASI432MM cameras at the same time:

- **Fibre camera:** shows the fibre tip and keeps a **fibre target circle** at the fibre position, so you can steer the star into the fibre.
- **Guide camera:** tracks a guide star and plots its drift.

The program runs on the computer the cameras are plugged into (Windows or Linux).
You use it from a web browser, on that computer or on any other computer on the same network.

## What it does (version 0.1)

| Feature | Details |
|---|---|
| Two cameras at once | Each camera runs in its own thread. A 600 s exposure on one never blocks the other. |
| Exposures up to 600 s | Progress bar and countdown, **Abort** at any time. Long exposures are saved to FITS automatically. |
| Camera settings | Exposure, gain, binning (1/2/4), USB bandwidth, plate scale. Remembered between sessions. |
| Fibre target circle | Set the centre by clicking, by typing X/Y, or with **Detect lit fibre**. Set the radius in px (the diameter is shown in arcsec once the plate scale is set). **Lock** stops accidental changes. |
| Star tracking | Click a star to select it. The centroid, FWHM, peak and SNR update every frame. The selection box follows slow drifts. Hot pixels are ignored. |
| Offset from fibre | dx, dy and distance in px and arcsec. The circle turns green when the star is inside the fibre. |
| Drift plot | dx and dy over time against a reference position (**Set reference here**). |
| FITS saving | Raw 16-bit data, never touched by the drawings. The header records camera, role, exposure, gain, binning, temperature, plate scale, star position and FWHM, and the fibre centre and radius. |
| Simulation mode | Two simulated cameras (fibre and guide) for working without hardware, or replay of a folder of old FITS files. |

All positions are stored and shown as **full-frame, unbinned sensor pixels** (0-based).
They stay valid when you change binning, and as long as the camera and fibre holder are not moved.

## Installation

### 1. Python

Install **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/). On Windows, tick *Add Python to PATH* during installation.

### 2. This program

Download the repository: **Code → Download ZIP**, then unzip it. Or use `git clone`.
Open a terminal in the folder (Windows: *PowerShell*; Linux: *Terminal*) and run:

```bash
python -m pip install -r requirements.txt
```

### 3. ZWO camera driver and SDK

1. Download from ZWO's website (*Software → Developers*): the **ASI Camera SDK** for your system. On Windows, install the **ASI camera driver** too.
2. Find the SDK library inside the download:
   - **Windows:** `lib\x64\ASICamera2.dll`
   - **Linux:** `lib/x64/libASICamera2.so` (or `armv8` on a Raspberry Pi)
3. **Linux only:** install the USB permission rule shipped with the SDK so you don't need root:
   ```bash
   sudo install lib/asi.rules /etc/udev/rules.d/
   sudo udevadm control --reload-rules && sudo udevadm trigger
   ```
   Then unplug and replug the cameras.

## Starting

```bash
# Windows
python -m odk20 --sdk "C:\path\to\ASICamera2.dll"

# Linux
python3 -m odk20 --sdk /path/to/libASICamera2.so
```

You only need `--sdk` the first time, because it is saved in `config.json`.
Your browser opens at **http://localhost:8000**.

On Windows you can also double-click `start_windows.bat`, and on Linux run `./start_linux.sh` (edit the SDK path inside first).

### Using it from another computer (for example the server)

```bash
python -m odk20 --host 0.0.0.0 --no-browser
```

Then open `http://<computer-name-or-IP>:8000` from any computer on the same network.
There is no password, so only do this on the observatory or university network, not on the open internet.

### Without cameras (simulation)

Start the program normally and choose **Simulator – fibre camera** and **Simulator – guide camera** in the camera lists.
To replay real data instead of synthetic images:

```bash
python -m odk20 --sim-folder "D:\ODK20\2026-11-20"
```

## Using it

1. **Connect each camera.** Choose a camera in each panel and press **Connect**. Both cameras have the same name, so they are numbered (`#0`, `#1`). Press **Single frame** to check which one is which. The program remembers your choice.
2. **Set exposure and gain**, then press **Start live**.
3. **Set the fibre target** (fibre camera):
   - type the known **Centre X / Y** and **Radius** and press **Apply**, or
   - light the fibre from behind, take a frame and press **Detect lit fibre**, or
   - choose **Set fibre centre** and click the image.

   Then tick **Lock position**.
4. **Select the star:** with **Select star** active, click the star. **Zoom to fibre** and **Zoom to star** help. You can also scroll to zoom and drag to pan.
5. **Move the telescope** until the star is inside the circle and the status turns green.
6. **Guide camera:** select a guide star and press **Set reference here**. The plot shows the drift from the reference.
7. **Save FITS** saves the current frame. Exposures of 10 s or longer are saved automatically to `data/<date>/`.

### Two cameras on one computer

The two USB 3 cameras share bandwidth when they are on the same USB controller.
Keep **USB bandwidth** at 40–50 % for each.
If frames fail, plug the cameras into different USB ports on the computer (not into one hub).

## Settings file

`config.json` is created next to where you start the program. You can edit it while the program is stopped. Useful keys:

| Key | Meaning |
|---|---|
| `zwo_sdk_path` | Path to `ASICamera2.dll` / `libASICamera2.so` |
| `data_dir` | Folder for FITS files (default `data`) |
| `autosave_min_exposure_s` | Exposures at least this long are saved automatically (default 10) |
| `pixel_size_um` | 9.0 for the ASI432MM |
| `preview_max_px` | Size of the image sent to the browser. Larger values give sharper zoom but slower updates over the network. |
| `fibre` | Fibre centre `x`, `y`, `radius_px`, `locked` |
| `cameras.fibre` / `cameras.guide` | Per-camera source, exposure, gain, binning, bandwidth, plate scale, last star position |

## Project layout

```
odk20/
  __main__.py      command line, starts the web server
  server.py        web API
  worker.py        one thread per camera: exposures, measurements, FITS
  analysis.py      background, centroid, FWHM, fibre detection, preview
  fits_io.py       FITS read/write (astropy, with a built-in fallback)
  config.py        config.json
  cameras/
    zwo.py         ZWO ASI cameras (zwoasi + ZWO SDK)
    simulated.py   simulated fibre and guide cameras, FITS replay
  web/             browser interface (HTML, CSS, JavaScript)
tests/             python -m pytest
```

## Planned next steps

- Focus scan and focus curve
- Plate solving (astrometry.net) to measure plate scale and camera orientation
- Automatic 10-minute stability test with report (before and after mount balancing)
- Dark frame subtraction for long exposures
- Fibre guiding: send corrections to the mount (ASCOM / Alpaca)

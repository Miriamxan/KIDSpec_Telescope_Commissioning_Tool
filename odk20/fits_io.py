"""Read and write FITS images.

Uses astropy when it is installed. A small built-in writer/reader for simple
2-D images is used otherwise, so the tool still works without astropy.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

try:  # pragma: no cover - depends on environment
    from astropy.io import fits as _afits
except Exception:  # pragma: no cover
    _afits = None


def write_fits(path: str | Path, data: np.ndarray, header: dict | None = None) -> Path:
    """Write a 2-D image. uint16 data is stored losslessly (BZERO=32768)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = header or {}
    if _afits is not None:
        hdu = _afits.PrimaryHDU(data)
        for k, v in header.items():
            if v is None:
                continue
            key = k.upper()
            if isinstance(v, tuple):
                hdu.header[key] = v
            else:
                hdu.header[key] = v
        hdu.writeto(path, overwrite=True)
        return path
    _write_simple(path, data, header)
    return path


def read_fits(path: str | Path) -> tuple[np.ndarray, dict]:
    """Return (image as float32 or uint16, header dict) of the first image HDU."""
    if _afits is not None:
        with _afits.open(path) as hdul:
            for hdu in hdul:
                if hdu.data is not None and hdu.data.ndim >= 2:
                    data = np.asarray(hdu.data)
                    while data.ndim > 2:
                        data = data[0]
                    return data.copy(), dict(hdu.header)
        raise ValueError(f"No image data in {path}")
    return _read_simple(Path(path))


# ---------------------------------------------------------------- fallback

def _card(key: str, value, comment: str = "") -> str:
    key = key.upper()[:8].ljust(8)
    if isinstance(value, tuple):
        value, comment = value
    if isinstance(value, bool):
        val = ("T" if value else "F").rjust(20)
    elif isinstance(value, (int, np.integer)):
        val = str(int(value)).rjust(20)
    elif isinstance(value, (float, np.floating)):
        val = repr(float(value)).upper().rjust(20)
    else:
        s = str(value).replace("'", "''")
        val = f"'{s:<8}'".ljust(20)
    card = f"{key}= {val}"
    if comment:
        card += f" / {comment}"
    return card[:80].ljust(80)


def _write_simple(path: Path, data: np.ndarray, header: dict) -> None:
    if data.dtype == np.uint16:
        out = (data.astype(np.int32) - 32768).astype(">i2")
        bitpix, extra = 16, [("BZERO", 32768), ("BSCALE", 1)]
    elif np.issubdtype(data.dtype, np.integer):
        out, bitpix, extra = data.astype(">i4"), 32, []
    else:
        out, bitpix, extra = data.astype(">f4"), -32, []
    cards = [
        _card("SIMPLE", True),
        _card("BITPIX", bitpix),
        _card("NAXIS", 2),
        _card("NAXIS1", data.shape[1]),
        _card("NAXIS2", data.shape[0]),
    ]
    cards += [_card(k, v) for k, v in extra]
    for k, v in header.items():
        if v is not None:
            cards.append(_card(k, v))
    cards.append("END".ljust(80))
    head = "".join(cards)
    head += " " * (-len(head) % 2880)
    body = out.tobytes()
    body += b"\0" * (-len(body) % 2880)
    with open(path, "wb") as f:
        f.write(head.encode("ascii", "replace"))
        f.write(body)


def _read_simple(path: Path) -> tuple[np.ndarray, dict]:
    raw = path.read_bytes()
    header: dict = {}
    pos = 0
    while True:
        block = raw[pos : pos + 2880].decode("ascii", "replace")
        pos += 2880
        done = False
        for i in range(0, 2880, 80):
            card = block[i : i + 80]
            key = card[:8].strip()
            if key == "END":
                done = True
                break
            if card[8:10] == "= ":
                v = card[10:].split("/")[0].strip()
                if v.startswith("'"):
                    v = v.strip("'").rstrip()
                elif v in ("T", "F"):
                    v = v == "T"
                else:
                    try:
                        v = int(v)
                    except ValueError:
                        try:
                            v = float(v)
                        except ValueError:
                            pass
                header[key] = v
        if done:
            break
    bitpix = header["BITPIX"]
    ny, nx = header["NAXIS2"], header["NAXIS1"]
    dtype = {8: ">u1", 16: ">i2", 32: ">i4", -32: ">f4", -64: ">f8"}[bitpix]
    n = nx * ny
    arr = np.frombuffer(raw, dtype=dtype, count=n, offset=pos).reshape(ny, nx)
    bzero, bscale = header.get("BZERO", 0), header.get("BSCALE", 1)
    if bitpix == 16 and bzero == 32768 and bscale == 1:
        return (arr.astype(np.int32) + 32768).astype(np.uint16), header
    if bzero or bscale != 1:
        return (arr.astype(np.float64) * bscale + bzero).astype(np.float32), header
    return arr.astype(arr.dtype.newbyteorder("=")), header

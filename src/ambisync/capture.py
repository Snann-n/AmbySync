"""DXGI Desktop Duplication screen capture with GDI StretchBlt resilience fallback."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import re
import time

import dxcam
import numpy as np

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


def list_monitors() -> list[str]:
    """Return human-readable display labels detected by DXGI."""
    try:
        raw = dxcam.output_info()
    except Exception:
        return ["Primary Monitor"]
    labels: list[str] = []
    for line in str(raw).splitlines():
        m = re.search(r"Device\[(\d+)\]\s+Output\[(\d+)\]:\s+Res:\((\d+,\s*\d+)\)", line)
        if m:
            labels.append(f"Display {len(labels) + 1} ({m.group(3).replace(' ', '')})")
    return labels or ["Primary Monitor"]


def _gdi_grab_rgb(out_w: int = 96, out_h: int = 54) -> np.ndarray | None:
    """Capture primary desktop downscaled to `out_w x out_h` RGB via GDI StretchBlt."""
    w_scr = _user32.GetSystemMetrics(0)
    h_scr = _user32.GetSystemMetrics(1)
    if w_scr <= 0 or h_scr <= 0:
        return None
    hdc_scr = _user32.GetDC(0)
    if not hdc_scr:
        return None
    hdc_mem = _gdi32.CreateCompatibleDC(hdc_scr)
    hbmp = _gdi32.CreateCompatibleBitmap(hdc_scr, out_w, out_h)
    old = _gdi32.SelectObject(hdc_mem, hbmp)
    try:
        _gdi32.SetStretchBltMode(hdc_mem, 3)  # COLORONCOLOR
        ok = _gdi32.StretchBlt(hdc_mem, 0, 0, out_w, out_h, hdc_scr, 0, 0, w_scr, h_scr, 0x00CC0020)
        if not ok:
            return None
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = out_w
        bmi.biHeight = -out_h
        bmi.biPlanes = 1
        bmi.biBitCount = 24
        buf = (ctypes.c_ubyte * (out_w * out_h * 3))()
        if _gdi32.GetDIBits(hdc_mem, hbmp, 0, out_h, buf, ctypes.byref(bmi), 0) == 0:
            return None
        arr = np.frombuffer(buf, dtype=np.uint8).reshape((out_h, out_w, 3))
        return arr[:, :, ::-1].copy()
    finally:
        _gdi32.SelectObject(hdc_mem, old)
        _gdi32.DeleteObject(hbmp)
        _gdi32.DeleteDC(hdc_mem)
        _user32.ReleaseDC(0, hdc_scr)


class ScreenCapturer:
    """DXGI Desktop Duplication capturer with automatic recovery and GDI fallback."""

    def __init__(self, monitor_index: int = 0) -> None:
        self.monitor_index = monitor_index
        self._cam = None
        self._last_dxgi_attempt = 0.0
        self.backend_name = "init"
        self.reinit()

    def reinit(self) -> None:
        """Recreate the DXGI camera, falling back to GDI StretchBlt on access/desktop errors."""
        self.close()
        self._last_dxgi_attempt = time.monotonic()
        try:
            self._cam = dxcam.create(output_idx=self.monitor_index, output_color="RGB")
            self.backend_name = "DXGI"
        except Exception:
            self._cam = None
            self.backend_name = "GDI"

    def grab(self) -> np.ndarray | None:
        """Grab latest RGB frame, returning None when unchanged or desktop is unavailable."""
        if self._cam is not None:
            try:
                frame = self._cam.grab()
                return frame
            except Exception:
                self.reinit()
                return None

        # Periodically retry DXGI if we fell back during UAC/lock/display transition.
        if (time.monotonic() - self._last_dxgi_attempt) > 4.0:
            self.reinit()
            if self._cam is not None:
                return self.grab()

        return _gdi_grab_rgb()

    def close(self) -> None:
        if self._cam is not None:
            try:
                self._cam.release()
            except Exception:
                pass
            self._cam = None

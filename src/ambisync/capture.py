"""DXGI Desktop Duplication screen capture with GDI StretchBlt resilience fallback."""

from __future__ import annotations

import ctypes
import logging
import re
import threading
import time
from ctypes import wintypes

import dxcam
import numpy as np

_log = logging.getLogger("ambisync.capture")

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

try:
    _user32.SetProcessDpiAwarenessContext.argtypes = [wintypes.HANDLE]
    _user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
    _user32.SetProcessDpiAwarenessContext(wintypes.HANDLE(-4))
except Exception:
    try:
        _user32.SetProcessDPIAware()
    except Exception:
        pass

_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.GetSystemMetrics.restype = ctypes.c_int
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.ReleaseDC.restype = ctypes.c_int

_MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
)
_user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, _MONITORENUMPROC, wintypes.LPARAM]
_user32.EnumDisplayMonitors.restype = wintypes.BOOL

_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
_gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteObject.restype = wintypes.BOOL
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.DeleteDC.restype = wintypes.BOOL
_gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
_gdi32.SetStretchBltMode.restype = ctypes.c_int
_gdi32.StretchBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]
_gdi32.StretchBlt.restype = wintypes.BOOL
_gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
]
_gdi32.GetDIBits.restype = ctypes.c_int


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


def list_monitor_targets() -> list[tuple[str, int, int]]:
    """Return `(label, device_idx, output_idx)` tuples detected by DXGI."""
    try:
        raw = dxcam.output_info()
    except Exception:
        return [("Primary Monitor", 0, 0)]
    targets: list[tuple[str, int, int]] = []
    for line in str(raw).splitlines():
        m = re.search(r"Device\[(\d+)\]\s+Output\[(\d+)\]:\s+Res:\((\d+,\s*\d+)\)", line)
        if m:
            dev_idx = int(m.group(1))
            out_idx = int(m.group(2))
            res = m.group(3).replace(" ", "")
            targets.append((f"Display {len(targets) + 1} ({res})", dev_idx, out_idx))
    return targets or [("Primary Monitor", 0, 0)]


def list_monitors() -> list[str]:
    """Return human-readable display labels detected by DXGI."""
    return [label for label, _, _ in list_monitor_targets()]


def _get_monitor_rect(monitor_index: int) -> tuple[int, int, int, int]:
    """Return `(left, top, width, height)` in virtual screen coordinates."""
    rects: list[tuple[int, int, int, int]] = []

    def _cb(_hmon, _hdc, lprect, _lparam):
        r = lprect.contents
        rects.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    proc = _MONITORENUMPROC(_cb)
    _user32.EnumDisplayMonitors(None, None, proc, 0)
    if rects:
        idx = min(max(0, monitor_index), len(rects) - 1)
        return rects[idx]
    return (0, 0, max(1, _user32.GetSystemMetrics(0)), max(1, _user32.GetSystemMetrics(1)))


class _GdiBufferCache:
    """Reuses GDI compatible DC, bitmap, and DIBits buffer across frames."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hdc_mem: wintypes.HDC | None = None
        self._hbmp: wintypes.HBITMAP | None = None
        self._old_obj: wintypes.HGDIOBJ | None = None
        self._buf: ctypes.Array | None = None
        self._size: tuple[int, int] | None = None

    def _release_locked(self) -> None:
        if self._hdc_mem and self._old_obj:
            _gdi32.SelectObject(self._hdc_mem, self._old_obj)
            self._old_obj = None
        if self._hbmp:
            _gdi32.DeleteObject(self._hbmp)
            self._hbmp = None
        if self._hdc_mem:
            _gdi32.DeleteDC(self._hdc_mem)
            self._hdc_mem = None
        self._buf = None
        self._size = None

    def close(self) -> None:
        with self._lock:
            self._release_locked()

    def grab(self, monitor_index: int = 0, out_w: int = 96, out_h: int = 54) -> np.ndarray | None:
        sx, sy, w_scr, h_scr = _get_monitor_rect(monitor_index)
        if w_scr <= 0 or h_scr <= 0:
            return None
        with self._lock:
            hdc_scr = _user32.GetDC(0)
            if not hdc_scr:
                return None
            try:
                if self._size != (out_w, out_h) or not self._hdc_mem or not self._hbmp:
                    self._release_locked()
                    hdc_mem = _gdi32.CreateCompatibleDC(hdc_scr)
                    if not hdc_mem:
                        return None
                    hbmp = _gdi32.CreateCompatibleBitmap(hdc_scr, out_w, out_h)
                    if not hbmp:
                        _gdi32.DeleteDC(hdc_mem)
                        return None
                    self._old_obj = _gdi32.SelectObject(hdc_mem, hbmp)
                    _gdi32.SetStretchBltMode(hdc_mem, 3)  # COLORONCOLOR
                    self._hdc_mem = hdc_mem
                    self._hbmp = hbmp
                    self._buf = (ctypes.c_ubyte * (out_w * out_h * 3))()
                    self._size = (out_w, out_h)

                ok = _gdi32.StretchBlt(
                    self._hdc_mem, 0, 0, out_w, out_h, hdc_scr, sx, sy, w_scr, h_scr, 0x00CC0020
                )
                if not ok:
                    self._release_locked()
                    return None

                bmi = _BITMAPINFOHEADER()
                bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
                bmi.biWidth = out_w
                bmi.biHeight = -out_h
                bmi.biPlanes = 1
                bmi.biBitCount = 24
                if _gdi32.GetDIBits(self._hdc_mem, self._hbmp, 0, out_h, self._buf, ctypes.byref(bmi), 0) == 0:
                    self._release_locked()
                    return None
                arr = np.frombuffer(self._buf, dtype=np.uint8).reshape((out_h, out_w, 3))
                return arr[:, :, ::-1].copy()
            finally:
                _user32.ReleaseDC(0, hdc_scr)


_gdi_cache = _GdiBufferCache()


def _gdi_grab_rgb(
    monitor_index: int = 0,
    out_w: int = 96,
    out_h: int = 54,
    cache: _GdiBufferCache | None = None,
) -> np.ndarray | None:
    """Capture target monitor downscaled to `out_w x out_h` RGB via cached GDI StretchBlt."""
    return (cache or _gdi_cache).grab(monitor_index=monitor_index, out_w=out_w, out_h=out_h)


def _dxgi_bgra_to_small_rgb(frame: np.ndarray | None, out_w: int = 96, out_h: int = 54) -> np.ndarray | None:
    """Convert BGRA DXGI frame to downsampled RGB without requiring OpenCV (`cv2`)."""
    if frame is None:
        return None
    if frame.ndim == 3 and frame.shape[2] == 4:
        step_y = max(1, frame.shape[0] // out_h)
        step_x = max(1, frame.shape[1] // out_w)
        return np.ascontiguousarray(frame[::step_y, ::step_x, 2::-1])
    return frame


class ScreenCapturer:
    """DXGI Desktop Duplication capturer with bounded failure failover to GDI StretchBlt."""

    def __init__(self, monitor_index: int = 0) -> None:
        self.DXGI_COOLDOWN_S = 30.0
        self.monitor_index = monitor_index
        self._cam = None
        self._dxgi_failures = 0
        self._dxgi_disabled = False
        self._last_dxgi_attempt = 0.0
        self._dxgi_retry_after = 0.0
        self._gdi = _GdiBufferCache()
        self.backend_name = "init"
        self.reinit()

    def reinit(self) -> None:
        """Initialize DXGI camera if not disabled, otherwise stay cleanly on GDI StretchBlt."""
        self.close()
        self._last_dxgi_attempt = time.monotonic()
        if self._dxgi_disabled and time.monotonic() < self._dxgi_retry_after:
            self.backend_name = "GDI"
            return
        self._dxgi_disabled = False
        targets = list_monitor_targets()
        idx = min(max(0, self.monitor_index), len(targets) - 1)
        _, dev_idx, out_idx = targets[idx]
        try:
            # output_color="BGRA" avoids dxcam importing missing optional cv2 dependency.
            self._cam = dxcam.create(device_idx=dev_idx, output_idx=out_idx, output_color="BGRA")
            self.backend_name = "DXGI"
            _log.info("Capture backend ready: DXGI (device=%s output=%s)", dev_idx, out_idx)
        except Exception as exc:
            self._cam = None
            self.backend_name = "GDI"
            _log.warning("DXGI create failed (%r); falling back to GDI StretchBlt", exc)

    def _grab_gdi(self) -> np.ndarray | None:
        return _gdi_grab_rgb(self.monitor_index, cache=self._gdi)

    def grab(self) -> np.ndarray | None:
        """Grab latest RGB frame, automatically failing over to GDI if DXGI grab throws."""
        if self._cam is not None:
            try:
                frame = self._cam.grab()
                self._dxgi_failures = 0
                return _dxgi_bgra_to_small_rgb(frame)
            except Exception as exc:
                self._dxgi_failures += 1
                _log.warning("DXGI grab failed #%d (%r)", self._dxgi_failures, exc)
                if self._dxgi_failures >= 2:
                    self._dxgi_disabled = True
                    self._dxgi_retry_after = time.monotonic() + self.DXGI_COOLDOWN_S
                    self.close()
                    self.backend_name = "GDI"
                    _log.info("Switched capture backend to GDI StretchBlt after repeated DXGI errors")
                    return self._grab_gdi()
                self.reinit()
                return None

        if (not self._dxgi_disabled and (time.monotonic() - self._last_dxgi_attempt) > 10.0) or (
            self._dxgi_disabled and time.monotonic() >= self._dxgi_retry_after
        ):
            self.reinit()
            if self._cam is not None:
                return self.grab()

        return self._grab_gdi()

    def close(self) -> None:
        if self._cam is not None:
            try:
                self._cam.release()
            except Exception:
                pass
            self._cam = None
        self._gdi.close()

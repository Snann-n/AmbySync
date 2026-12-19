"""CLI and GUI entry point for AmbiSync."""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import sys
from ctypes import wintypes
from logging.handlers import RotatingFileHandler
from pathlib import Path

from ambisync.ui import AmbiSyncApp


def _setup_logging() -> None:
    appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    log_dir = appdata / "AmbiSync"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "ambisync.log", maxBytes=256_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        handlers=[handler],
        force=True,
    )


def _acquire_single_instance_mutex() -> int | None:
    """Prevent duplicate background instances from fighting over USB HID handles."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CreateMutexW.restype = wintypes.HANDLE
    handle = k32.CreateMutexW(None, False, "Local\\AmbiSyncSingleInstance")
    if not handle:
        return None
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        k32.CloseHandle(handle)
        return None
    return handle


def _focus_existing_window() -> None:
    """Restore and foreground the existing AmbiSync window on duplicate launch."""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        hwnd = user32.FindWindowW(None, "AmbiSync — Anime & Cinema RGB")
        if not hwnd:
            return
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    except Exception:
        logging.getLogger("ambisync").debug("Could not focus existing window", exc_info=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ambisync", description="AmbiSync Anime & Cinema Keyboard Ambilight")
    parser.add_argument("--minimized", action="store_true", help="Launch directly into the Windows system tray")
    args = parser.parse_args(argv)

    _setup_logging()
    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        logging.getLogger("ambisync").info("Another AmbiSync instance is already running; exiting duplicate.")
        _focus_existing_window()
        return 0

    try:
        app = AmbiSyncApp(start_minimized=args.minimized)
        app.run()
    except Exception:
        logging.getLogger("ambisync").exception("Fatal error in AmbiSync")
        raise
    finally:
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL
            k32.CloseHandle(mutex)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

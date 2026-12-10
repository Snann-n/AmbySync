"""CLI and GUI entry point for AmbiSync."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ambisync", description="AmbiSync Anime & Cinema Keyboard Ambilight")
    parser.add_argument("--minimized", action="store_true", help="Launch directly into the Windows system tray")
    args = parser.parse_args(argv)

    _setup_logging()
    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        logging.getLogger("ambisync").info("Another AmbiSync instance is already running; exiting duplicate.")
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

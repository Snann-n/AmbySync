"""Universal USB HID hardware discovery and OpenRGB driver auto-setup helpers."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time

from ambisync.hid_win32 import HidDeviceInfo, enumerate_hid_devices

_log = logging.getLogger("ambisync.discovery")

ASUS_VID = 0x0B05
ASUS_AURA_PIDS: frozenset[int] = frozenset({
    0x19B6, 0x1A30, 0x1854, 0x1869, 0x1866, 0x1822, 0x1837, 0x184A, 0x183D,
    0x8502, 0x1807, 0x17E0, 0x1ABE, 0x1B4C, 0x1B6E, 0x1B2C, 0x8854, 0x1CE7,
    0x1CE6, 0x1BF2, 0x1BF3, 0x1CD7, 0x1CD8, 0x4B42, 0x18C6,
})

EVISION_VIDS: frozenset[int] = frozenset({0x320F})

# Common external RGB keyboard USB Vendor IDs that OpenRGB drives universally.
EXTERNAL_RGB_KB_VIDS: frozenset[int] = frozenset({
    0x1532,  # Razer
    0x1B1C,  # Corsair
    0x046D,  # Logitech
    0x1038,  # SteelSeries
    0x0951,  # HyperX
    0x03F0,  # HyperX / HP
    0x2516,  # Cooler Master
    0x3434,  # Keychron
    0x04D9,  # Holtek / Ducky / Redragon legacy
    0x3233,  # Ducky
    0x31E3,  # Wooting
    0x258A,  # SinoWealth / Royal Kludge / Redragon
    0x3151,  # Epomaker / Royuan
    0x1EA7,  # Sharkoon / OEM RGB
    0x0C45,  # Microdia / Sonix QMK
})


@dataclass(frozen=True, slots=True)
class DetectedDevice:
    """One detected keyboard or RGB controller discovered on this PC."""

    kind: str  # "asus_aura" | "evision_v2" | "openrgb" | "external_keyboard"
    name: str
    vid: int
    pid: int
    backend: str
    needs_driver: bool


@dataclass(frozen=True, slots=True)
class DiscoverySnapshot:
    """Full snapshot of native + OpenRGB hardware & driver readiness."""

    devices: tuple[DetectedDevice, ...]
    openrgb_installed: bool
    openrgb_running: bool
    needs_openrgb_setup: bool
    summary: str


def is_asus_aura_interface(dev: HidDeviceInfo) -> bool:
    """True if HID interface is an ASUS ROG/TUF/Zephyrus Aura lighting endpoint."""
    if dev.vid != ASUS_VID or dev.feat_len < 64 or dev.out_len < 64:
        return False
    if dev.usage_page == 0xFF31 and dev.usage == 0x0079:
        return True
    return dev.pid in ASUS_AURA_PIDS and dev.usage_page >= 0xFF00 and dev.usage != 0x0076


def is_evision_v2_interface(dev: HidDeviceInfo) -> bool:
    """True if HID interface speaks EVision V2 (`0xFF1C:0x0092`, e.g., EvoFox/Redragon/Ajazz)."""
    return (
        dev.vid in EVISION_VIDS
        and dev.usage_page == 0xFF1C
        and dev.usage == 0x0092
        and dev.out_len >= 64
    )


def classify_hid_devices(
    infos: list[HidDeviceInfo],
    openrgb_running: bool,
    openrgb_installed: bool,
    openrgb_device_names: tuple[str, ...] = (),
) -> list[DetectedDevice]:
    """Classify attached HID interfaces into native drivers and external keyboards."""
    devices: list[DetectedDevice] = []
    seen_native: set[tuple[str, int, int]] = set()
    seen_ext: set[tuple[int, int]] = set()
    vendor_rgb_pairs = {
        (d.vid, d.pid)
        for d in infos
        if d.usage_page >= 0xFF00 and (d.out_len >= 32 or d.feat_len >= 32)
    }

    for dev in infos:
        if is_asus_aura_interface(dev):
            key = ("asus_aura", dev.vid, dev.pid)
            if key not in seen_native:
                seen_native.add(key)
                label = dev.product_name or f"ASUS Aura ({dev.vid:04X}:{dev.pid:04X})"
                devices.append(DetectedDevice("asus_aura", label, dev.vid, dev.pid, "Native Direct HID", False))
            continue

        if is_evision_v2_interface(dev):
            key = ("evision_v2", dev.vid, dev.pid)
            if key not in seen_native:
                seen_native.add(key)
                label = dev.product_name or f"EVision V2 Keyboard ({dev.vid:04X}:{dev.pid:04X})"
                devices.append(DetectedDevice("evision_v2", label, dev.vid, dev.pid, "Native Direct 0x12", False))
            continue

        is_hid_kb = dev.usage_page == 0x0001 and dev.usage == 0x0006
        is_known_rgb = dev.vid in EXTERNAL_RGB_KB_VIDS or (
            dev.vid not in (0, ASUS_VID, *EVISION_VIDS) and (dev.vid, dev.pid) in vendor_rgb_pairs
        )
        if is_hid_kb and is_known_rgb and (dev.vid, dev.pid) not in seen_ext:
            seen_ext.add((dev.vid, dev.pid))
            label = dev.product_name or f"External Keyboard ({dev.vid:04X}:{dev.pid:04X})"
            backend = "OpenRGB SDK" if openrgb_running else ("OpenRGB Installed (Stopped)" if openrgb_installed else "Needs OpenRGB")
            devices.append(
                DetectedDevice(
                    "external_keyboard",
                    label,
                    dev.vid,
                    dev.pid,
                    backend,
                    needs_driver=not openrgb_running,
                )
            )

    for orgb_name in openrgb_device_names:
        devices.append(DetectedDevice("openrgb", orgb_name, 0, 0, "OpenRGB SDK", False))

    return devices


def is_openrgb_server_reachable(host: str = "127.0.0.1", port: int = 6742, timeout_s: float = 0.15) -> bool:
    """Quick TCP probe checking whether an OpenRGB SDK server is accepting connections."""
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


def find_openrgb_executable() -> Path | None:
    """Locate `OpenRGB.exe` on common Windows install paths or `PATH`."""
    which = shutil.which("OpenRGB") or shutil.which("OpenRGB.exe")
    if which:
        return Path(which)

    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "OpenRGB" / "OpenRGB.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "OpenRGB" / "OpenRGB.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OpenRGB" / "OpenRGB.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "OpenRGB.exe",
    ]
    for cand in candidates:
        if cand and cand.is_file():
            return cand
    return None


def launch_openrgb_server(exe_path: Path | None = None, wait_s: float = 4.0) -> bool:
    """Start OpenRGB minimized as an SDK server if installed."""
    if is_openrgb_server_reachable():
        return True
    exe = exe_path or find_openrgb_executable()
    if exe is None:
        return False
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        subprocess.Popen(
            [str(exe), "--server", "--startminimized"],
            cwd=str(exe.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except OSError as exc:
        _log.warning("Failed to start OpenRGB server %s: %r", exe, exc)
        return False

    deadline = time.monotonic() + max(0.5, wait_s)
    while time.monotonic() < deadline:
        if is_openrgb_server_reachable(timeout_s=0.2):
            return True
        time.sleep(0.25)
    return is_openrgb_server_reachable(timeout_s=0.2)


def install_openrgb_via_winget(timeout_s: int = 180) -> tuple[bool, str]:
    """Install OpenRGB silently via winget (or launch if already present) for universal device drivers."""
    existing = find_openrgb_executable()
    if existing is not None:
        started = launch_openrgb_server(existing)
        return (started, "OpenRGB already installed and server started." if started else "OpenRGB found, please start SDK Server on port 6742.")

    winget = shutil.which("winget")
    if not winget:
        return (False, "winget is not available; install OpenRGB manually from openrgb.org.")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [
                winget, "install", "--exact", "--id", "OpenRGB.OpenRGB",
                "--accept-package-agreements", "--accept-source-agreements", "--silent",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=creationflags,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return (False, f"winget install failed: {exc}")

    exe = find_openrgb_executable()
    if exe is None:
        detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip().splitlines()
        msg = detail[-1] if detail else f"exit code {proc.returncode}"
        return (False, f"OpenRGB install did not complete ({msg}).")

    if launch_openrgb_server(exe):
        return (True, "OpenRGB installed and universal SDK driver started.")
    return (False, "OpenRGB installed — open it once and click SDK Server -> Start Server.")


def discover_hardware(openrgb_device_names: tuple[str, ...] = ()) -> DiscoverySnapshot:
    """Scan local USB HID + OpenRGB availability to report active devices and driver needs."""
    infos = enumerate_hid_devices()
    installed = find_openrgb_executable() is not None
    running = is_openrgb_server_reachable()
    devices = tuple(classify_hid_devices(infos, running, installed, openrgb_device_names))

    has_native = any(d.kind in ("asus_aura", "evision_v2") for d in devices)
    needs_setup = (not running) and (any(d.needs_driver for d in devices) or (not has_native))
    if devices:
        summary = ", ".join(d.name for d in devices[:3])
    elif running:
        summary = "OpenRGB ready (scanning devices...)"
    else:
        summary = "No supported native keyboard detected yet"

    return DiscoverySnapshot(
        devices=devices,
        openrgb_installed=installed,
        openrgb_running=running,
        needs_openrgb_setup=needs_setup,
        summary=summary,
    )

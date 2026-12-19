"""Presets, persistent user settings, and G-Helper Aura state inspection."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import winreg
from dataclasses import asdict, dataclass, field
from pathlib import Path

POLLING_GHELPER_MODES = frozenset({20, 21, 22, 23, 25, 26, 27})
DEFAULT_RESTORE_COLOR = (180, 220, 255)
AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "AmbiSync"


@dataclass(frozen=True, slots=True)
class SyncSettings:
    """User-tunable screen-to-keyboard colour synchronization parameters."""

    preset: str = "Anime"
    vibrancy: float = 1.45
    gamma: float = 0.85
    brightness: float = 1.0
    smoothness: float = 0.28
    scene_cut_alpha: float = 0.70
    dark_floor: int = 8
    black_bar_crop: bool = True
    target_fps: int = 45
    monitor_index: int = 0
    asus_enabled: bool = True
    ronin_enabled: bool = True
    openrgb_enabled: bool = True
    asus_brightness: float = 1.0
    ronin_brightness: float = 1.0
    openrgb_brightness: float = 1.0
    pause_on_lock: bool = True
    app_profiles_enabled: bool = False
    app_profiles: dict[str, str] = field(default_factory=dict)


PRESETS: dict[str, SyncSettings] = {
    "Anime": SyncSettings(
        preset="Anime",
        vibrancy=1.45,
        gamma=0.85,
        brightness=1.0,
        smoothness=0.28,
        scene_cut_alpha=0.70,
        dark_floor=8,
        black_bar_crop=True,
        target_fps=45,
    ),
    "Cinema": SyncSettings(
        preset="Cinema",
        vibrancy=1.25,
        gamma=0.90,
        brightness=0.95,
        smoothness=0.14,
        scene_cut_alpha=0.45,
        dark_floor=4,
        black_bar_crop=True,
        target_fps=45,
    ),
    "Gaming": SyncSettings(
        preset="Gaming",
        vibrancy=1.35,
        gamma=0.88,
        brightness=1.0,
        smoothness=0.65,
        scene_cut_alpha=0.88,
        dark_floor=2,
        black_bar_crop=False,
        target_fps=60,
    ),
    "Chill": SyncSettings(
        preset="Chill",
        vibrancy=1.18,
        gamma=0.95,
        brightness=0.55,
        smoothness=0.08,
        scene_cut_alpha=0.25,
        dark_floor=6,
        black_bar_crop=True,
        target_fps=30,
    ),
}


@dataclass(frozen=True, slots=True)
class GHelperState:
    """Snapshot of relevant ASUS Aura settings from G-Helper's config.json."""

    aura_mode: int = 0
    color1: tuple[int, int, int] = DEFAULT_RESTORE_COLOR
    color2: tuple[int, int, int] = (0, 0, 0)
    speed: int = 1
    is_polling_conflict: bool = False


def _appdata_dir() -> Path:
    return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))


def default_ghelper_config_path() -> Path:
    return _appdata_dir() / "GHelper" / "config.json"


def default_settings_path() -> Path:
    return _appdata_dir() / "AmbiSync" / "settings.json"


def default_icon_path() -> Path:
    return _appdata_dir() / "AmbiSync" / "ambisync.ico"


def autostart_command() -> str:
    """Build quiet `--minimized` launch command using `pythonw.exe` when available."""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    runner = pythonw if pythonw.exists() else exe
    return f'"{runner}" -m ambisync --minimized'


def is_autostart_enabled() -> bool:
    """Check whether AmbiSync has a Windows CurrentVersion\\Run entry."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return True
    except OSError:
        return False


def set_autostart_enabled(enabled: bool, command: str | None = None) -> bool:
    """Register or remove AmbiSync under HKCU CurrentVersion\\Run."""
    try:
        if enabled:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH) as key:
                winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, command or autostart_command())
        else:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
                try:
                    winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def _unpack_argb(value: object, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    """Decode a .NET signed/unsigned 32-bit ARGB integer into (R, G, B)."""
    if not isinstance(value, int):
        return fallback
    u32 = value & 0xFFFFFFFF
    return ((u32 >> 16) & 0xFF, (u32 >> 8) & 0xFF, u32 & 0xFF)


def read_ghelper_state(config_path: Path | None = None) -> GHelperState:
    """Inspect G-Helper config.json for Aura restore data and polling-mode conflicts."""
    path = config_path or default_ghelper_config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return GHelperState()
    except (OSError, json.JSONDecodeError):
        return GHelperState()

    mode = raw.get("aura_mode", 0)
    mode_int = mode if isinstance(mode, int) else 0
    speed = raw.get("aura_speed", 1)
    speed_int = speed if isinstance(speed, int) else 1
    return GHelperState(
        aura_mode=mode_int,
        color1=_unpack_argb(raw.get("aura_color"), DEFAULT_RESTORE_COLOR),
        color2=_unpack_argb(raw.get("aura_color2"), (0, 0, 0)),
        speed=max(0, min(2, speed_int)),
        is_polling_conflict=mode_int in POLLING_GHELPER_MODES,
    )


def load_user_settings(path: Path | None = None) -> SyncSettings:
    """Load persisted AmbiSync user settings, falling back to the Anime preset."""
    target = path or default_settings_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return PRESETS["Anime"]
    except (OSError, json.JSONDecodeError):
        return PRESETS["Anime"]

    base = asdict(PRESETS["Anime"])
    bool_fields = {"black_bar_crop", "asus_enabled", "ronin_enabled", "openrgb_enabled", "pause_on_lock", "app_profiles_enabled"}
    float_limits = {
        "vibrancy": (0.0, 3.0), "gamma": (0.1, 3.0), "brightness": (0.0, 2.0),
        "smoothness": (0.0, 0.99), "scene_cut_alpha": (0.0, 1.0),
        "asus_brightness": (0.0, 2.0), "ronin_brightness": (0.0, 2.0),
        "openrgb_brightness": (0.0, 2.0),
    }
    for name in bool_fields:
        value = raw.get(name)
        if isinstance(value, bool):
            base[name] = value
    for name, (low, high) in float_limits.items():
        value = raw.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            base[name] = max(low, min(high, float(value)))
    for name, low, high in (("dark_floor", 0, 255), ("target_fps", 5, 90), ("monitor_index", 0, 64)):
        value = raw.get(name)
        if isinstance(value, int) and not isinstance(value, bool):
            base[name] = max(low, min(high, value))
    if isinstance(raw.get("preset"), str) and (raw["preset"] in PRESETS or raw["preset"] == "Custom"):
        base["preset"] = raw["preset"]
    profiles = raw.get("app_profiles")
    if isinstance(profiles, dict):
        base["app_profiles"] = {
            str(exe).strip().lower(): (str(preset) if preset == "pause" or preset in PRESETS else "")
            for exe, preset in profiles.items()
            if str(exe).strip() and (preset == "pause" or preset in PRESETS)
        }
    return SyncSettings(**base)


def save_user_settings(settings: SyncSettings, path: Path | None = None) -> None:
    """Persist AmbiSync settings atomically to disk."""
    target = path or default_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False) as stream:
            temp_name = stream.name
            stream.write(json.dumps(asdict(settings), indent=2))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)

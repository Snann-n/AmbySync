"""Compact dark control window and Windows system tray UI for AmbiSync."""

from __future__ import annotations

import atexit
import signal
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field, replace
from pathlib import Path

import customtkinter as ctk
import pystray
from PIL import Image, ImageDraw

from ambisync.capture import list_monitors
from ambisync.config import (
    PRESETS,
    SyncSettings,
    default_icon_path,
    is_autostart_enabled,
    load_user_settings,
    save_user_settings,
    set_autostart_enabled,
)
from ambisync.discovery import (
    disable_openrgb_native_detectors,
    install_openrgb_via_winget,
    open_openrgb_gui,
)
from ambisync.engine import AmbiSyncEngine
from ambisync.win_events import WinEventMonitor

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

_BG = "#0b0d12"
_CARD = "#13161f"
_LINE = "#232836"
_CYAN = "#22d3ee"
_GREEN = "#34d399"
_AMBER = "#fbbf24"
_RED = "#f87171"
_TEXT = "#eef2f7"
_MUTED = "#8b93a7"


def create_tray_icon_image(paused: bool = False) -> Image.Image:
    """Render a crisp 64x64 AmbiSync spectrum badge icon for the Windows tray."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(14, 17, 24, 255), outline=(42, 48, 64, 255), width=2)
    if paused:
        draw.rectangle((22, 20, 28, 44), fill=(139, 147, 167, 255))
        draw.rectangle((36, 20, 42, 44), fill=(139, 147, 167, 255))
    else:
        colors = [(255, 70, 90, 255), (251, 191, 36, 255), (34, 211, 238, 255), (167, 139, 250, 255)]
        for idx, col in enumerate(colors):
            x0 = 12 + idx * 10
            draw.rounded_rectangle((x0, 18, x0 + 8, 46), radius=3, fill=col)
    return img


def ensure_app_icon(target_path: Path | None = None) -> Path | None:
    """Create a multi-size Windows `.ico` from the spectrum badge if missing."""
    path = target_path or default_icon_path()
    try:
        if not path.exists() or path.stat().st_size == 0:
            path.parent.mkdir(parents=True, exist_ok=True)
            img = create_tray_icon_image(paused=False)
            img.save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
        return path
    except OSError:
        return None


@dataclass(frozen=True, slots=True)
class KeyTestState:
    """Snapshot produced by `KeyTestTracker` for switch chatter & NKRO testing."""

    last_event: str
    active_count: int
    peak_simultaneous: int
    chatter_count: int
    chatter_keys: tuple[str, ...] = field(default_factory=tuple)


class KeyTestTracker:
    """Tracks key press timing, simultaneous NKRO depth, and mechanical switch chatter."""

    def __init__(self, chatter_threshold_ms: float = 25.0) -> None:
        self._chatter_ms = chatter_threshold_ms
        self._pressed_at: dict[str, float] = {}
        self._released_at: dict[str, float] = {}
        self._peak = 0
        self._chatter_count = 0
        self._chatter_keys: list[str] = []
        self._last_event = "Click box & press any keys..."

    def reset(self) -> KeyTestState:
        self._pressed_at.clear()
        self._released_at.clear()
        self._peak = 0
        self._chatter_count = 0
        self._chatter_keys.clear()
        self._last_event = "Cleared — type keys to test."
        return self.snapshot()

    def on_press(self, key_name: str, now: float | None = None, identity: str | None = None) -> KeyTestState:
        ts = time.perf_counter() if now is None else now
        k = identity or key_name or "?"
        if k in self._pressed_at:
            return self.snapshot()  # Ignore OS key auto-repeat while physically held
        prev_rel = self._released_at.get(k)
        chatter_note = ""
        if prev_rel is not None:
            gap_ms = (ts - prev_rel) * 1000.0
            if 0.0 <= gap_ms < self._chatter_ms:
                self._chatter_count += 1
                if k not in self._chatter_keys:
                    self._chatter_keys.append(k)
                chatter_note = f" [CHATTER {gap_ms:.0f}ms]"
        self._pressed_at[k] = ts
        self._peak = max(self._peak, len(self._pressed_at))
        self._last_event = f"DOWN '{k}'{chatter_note}"
        return self.snapshot()

    def on_release(self, key_name: str, now: float | None = None, identity: str | None = None) -> KeyTestState:
        ts = time.perf_counter() if now is None else now
        k = identity or key_name or "?"
        down_ts = self._pressed_at.pop(k, None)
        self._released_at[k] = ts
        if down_ts is not None:
            held_ms = (ts - down_ts) * 1000.0
            self._last_event = f"UP '{k}' (held {held_ms:.0f}ms)"
        else:
            self._last_event = f"UP '{k}'"
        return self.snapshot()

    def snapshot(self) -> KeyTestState:
        return KeyTestState(
            last_event=self._last_event,
            active_count=len(self._pressed_at),
            peak_simultaneous=self._peak,
            chatter_count=self._chatter_count,
            chatter_keys=tuple(self._chatter_keys),
        )


class AmbiSyncApp:
    """Desktop HUD + system tray controller managing the AmbiSyncEngine lifecycle."""

    def __init__(self, start_minimized: bool = False) -> None:
        self.settings: SyncSettings = load_user_settings()
        self.engine = AmbiSyncEngine(self.settings)
        self._closing = False
        self._tray: pystray.Icon | None = None
        self._start_minimized = start_minimized

        self.root = ctk.CTk()
        self.root.title("AmbiSync — Anime & Cinema RGB")
        self.root.geometry("450x740")
        self.root.resizable(False, False)
        self.root.configure(fg_color=_BG)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        ico = ensure_app_icon()
        if ico is not None:
            try:
                self.root.iconbitmap(str(ico))
            except Exception:
                pass

        self._ronin_cells: list[list[int]] = []
        self._asus_cells: list[int] = []
        self._sliders_updating = False
        self._quit_requested = False
        self._last_fit_h = 0
        self._ui_tick = 0
        self._known_monitors: list[str] = []
        self._driver_installing = False
        self._driver_status_msg = ""
        self._drivers_win: ctk.CTkToplevel | None = None
        self._key_tracker = KeyTestTracker()
        self._win_events = WinEventMonitor(
            on_lock=self._on_win_lock,
            on_unlock=self._on_win_unlock,
            on_hotkey=self._on_win_hotkey,
        )
        self._build_ui()
        self._fit_window_height()

        atexit.register(self._safe_shutdown)
        for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                try:
                    signal.signal(sig, self._on_signal)
                except (ValueError, OSError):
                    pass

    def _build_ui(self) -> None:
        pad = {"padx": 12}
        # Header
        hdr = ctk.CTkFrame(self.root, fg_color="transparent")
        hdr.pack(fill="x", padx=12, pady=(10, 6))
        ctk.CTkLabel(hdr, text="AMBISYNC", font=("Segoe UI", 17, "bold"), height=22, text_color=_TEXT).pack(side="left")
        self.drivers_btn = ctk.CTkButton(
            hdr,
            text="Drivers & Keys",
            command=self.open_drivers_window,
            height=24,
            width=102,
            font=("Segoe UI", 11, "bold"),
            fg_color="#1f2533",
            hover_color="#2d3548",
        )
        self.drivers_btn.pack(side="right", padx=(8, 0))
        self.fps_lbl = ctk.CTkLabel(hdr, text="0.0 FPS · DXGI", font=("Consolas", 12), height=20, text_color=_CYAN)
        self.fps_lbl.pack(side="right")

        # Device badges & enable toggles card
        dev_card = ctk.CTkFrame(self.root, fg_color=_CARD, corner_radius=12, border_width=1, border_color=_LINE)
        dev_card.pack(fill="x", **pad, pady=(0, 8))
        row_dev = ctk.CTkFrame(dev_card, fg_color="transparent")
        row_dev.pack(fill="x", padx=12, pady=(8, 4))
        self.asus_en_var = ctk.BooleanVar(value=self.settings.asus_enabled)
        self.asus_badge = ctk.CTkCheckBox(
            row_dev,
            text="● ASUS Aura",
            variable=self.asus_en_var,
            command=self._on_slider_change,
            font=("Segoe UI", 12, "bold"),
            text_color=_MUTED,
            checkbox_width=18,
            checkbox_height=18,
            fg_color="#0891b2",
            hover_color="#0e7490",
        )
        self.asus_badge.pack(side="left")

        self.ronin_en_var = ctk.BooleanVar(value=self.settings.ronin_enabled)
        self.ronin_badge = ctk.CTkCheckBox(
            row_dev,
            text="● EVision / Ronin",
            variable=self.ronin_en_var,
            command=self._on_slider_change,
            font=("Segoe UI", 12, "bold"),
            text_color=_MUTED,
            checkbox_width=18,
            checkbox_height=18,
            fg_color="#0891b2",
            hover_color="#0e7490",
        )
        self.ronin_badge.pack(side="right")

        row_dev2 = ctk.CTkFrame(dev_card, fg_color="transparent")
        row_dev2.pack(fill="x", padx=12, pady=(0, 8))
        self.orgb_en_var = ctk.BooleanVar(value=self.settings.openrgb_enabled)
        self.orgb_badge = ctk.CTkCheckBox(
            row_dev2,
            text="○ OpenRGB Universal",
            variable=self.orgb_en_var,
            command=self._on_slider_change,
            font=("Segoe UI", 12, "bold"),
            text_color=_MUTED,
            checkbox_width=18,
            checkbox_height=18,
            fg_color="#0891b2",
            hover_color="#0e7490",
        )
        self.orgb_badge.pack(side="left")
        self.setup_driver_btn = ctk.CTkButton(
            row_dev2,
            text="Install / Start OpenRGB",
            command=self._on_install_drivers,
            height=24,
            width=155,
            font=("Segoe UI", 11, "bold"),
            fg_color="#1d4ed8",
            hover_color="#1e40af",
        )

        self.notice_lbl = ctk.CTkLabel(
            dev_card,
            text="",
            font=("Segoe UI", 11),
            text_color=_AMBER,
            wraplength=400,
            justify="left",
            height=18,
        )

        # Live 2D Preview Card
        prev_card = ctk.CTkFrame(self.root, fg_color=_CARD, corner_radius=12, border_width=1, border_color=_LINE)
        prev_card.pack(fill="x", **pad, pady=(0, 8))
        ctk.CTkLabel(
            prev_card, text="LIVE SPATIAL PREVIEW", font=("Segoe UI", 10, "bold"), height=16, text_color=_MUTED
        ).pack(anchor="w", padx=12, pady=(6, 3))
        self.preview_canvas = tk.Canvas(prev_card, width=404, height=112, bg="#080a0f", highlightthickness=0)
        self.preview_canvas.pack(padx=10, pady=(0, 8))
        self._init_preview_cells()

        # Presets Card
        pre_card = ctk.CTkFrame(self.root, fg_color=_CARD, corner_radius=12, border_width=1, border_color=_LINE)
        pre_card.pack(fill="x", **pad, pady=(0, 8))
        ctk.CTkLabel(
            pre_card, text="PROFILE PRESET", font=("Segoe UI", 10, "bold"), height=16, text_color=_MUTED
        ).pack(anchor="w", padx=12, pady=(6, 3))
        self.preset_seg = ctk.CTkSegmentedButton(
            pre_card,
            values=[*PRESETS.keys(), "Custom"],
            command=self._on_preset_selected,
            selected_color="#0891b2",
            selected_hover_color="#0e7490",
        )
        self.preset_seg.set(self.settings.preset if self.settings.preset in PRESETS else "Anime")
        self.preset_seg.pack(fill="x", padx=12, pady=(0, 8))

        # Sliders Card
        sl_card = ctk.CTkFrame(self.root, fg_color=_CARD, corner_radius=12, border_width=1, border_color=_LINE)
        sl_card.pack(fill="x", **pad, pady=(0, 8))

        self.brightness_val, self.brightness_sl = self._add_slider(sl_card, "Brightness", 0.2, 1.0, self._on_slider_change)
        self.vibrancy_val, self.vibrancy_sl = self._add_slider(sl_card, "Anime Vibrancy", 0.8, 2.0, self._on_slider_change)
        self.smooth_val, self.smooth_sl = self._add_slider(sl_card, "Pan Smoothness", 0.05, 0.85, self._on_slider_change)
        self.floor_val, self.floor_sl = self._add_slider(sl_card, "Dark Ambient Floor", 0, 28, self._on_slider_change, steps=28)

        # Compact side-by-side per-device brightness trims
        trims = ctk.CTkFrame(sl_card, fg_color="transparent")
        trims.pack(fill="x", padx=12, pady=(2, 2))
        trims.grid_columnconfigure((0, 1), weight=1)
        left_trim = ctk.CTkFrame(trims, fg_color="transparent")
        left_trim.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.asus_trim_val, self.asus_trim_sl = self._add_slider(left_trim, "ASUS Trim", 0.2, 1.0, self._on_slider_change, steps=16)
        right_trim = ctk.CTkFrame(trims, fg_color="transparent")
        right_trim.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self.ronin_trim_val, self.ronin_trim_sl = self._add_slider(right_trim, "Ronin Trim", 0.2, 1.0, self._on_slider_change, steps=16)
        self.orgb_trim_val, self.orgb_trim_sl = self._add_slider(sl_card, "OpenRGB Trim", 0.2, 1.0, self._on_slider_change, steps=16)

        opts = ctk.CTkFrame(sl_card, fg_color="transparent")
        opts.pack(fill="x", padx=12, pady=(4, 4))
        self.crop_var = ctk.BooleanVar(value=self.settings.black_bar_crop)
        self.crop_sw = ctk.CTkSwitch(
            opts,
            text="Auto Black-Bar Crop",
            variable=self.crop_var,
            command=self._on_slider_change,
            progress_color="#0891b2",
        )
        self.crop_sw.pack(side="left")

        monitors = list_monitors()
        self._known_monitors = list(monitors)
        self.mon_menu = ctk.CTkOptionMenu(
            opts,
            values=monitors,
            width=165,
            command=self._on_monitor_change,
            fg_color="#1d2230",
            button_color="#283044",
        )
        sel_idx = min(self.settings.monitor_index, len(monitors) - 1)
        self.mon_menu.set(monitors[sel_idx])
        self.mon_menu.pack(side="right")

        opts2 = ctk.CTkFrame(sl_card, fg_color="transparent")
        opts2.pack(fill="x", padx=12, pady=(2, 8))
        self.autostart_var = ctk.BooleanVar(value=is_autostart_enabled())
        self.autostart_sw = ctk.CTkSwitch(
            opts2,
            text="Start at Login (Tray)",
            variable=self.autostart_var,
            command=self._on_autostart_toggle,
            progress_color="#0891b2",
        )
        self.autostart_sw.pack(side="left")

        self.pause_lock_var = ctk.BooleanVar(value=self.settings.pause_on_lock)
        self.pause_lock_sw = ctk.CTkSwitch(
            opts2,
            text="Pause on Lock/Sleep",
            variable=self.pause_lock_var,
            command=self._on_slider_change,
            progress_color="#0891b2",
        )
        self.pause_lock_sw.pack(side="right")

        self.app_profiles_var = ctk.BooleanVar(value=self.settings.app_profiles_enabled)
        self.app_profiles_sw = ctk.CTkSwitch(
            opts2, text="Per-App Auto-Profiles", variable=self.app_profiles_var,
            command=self._on_slider_change, progress_color="#0891b2",
        )
        self.app_profiles_sw.pack(side="right", padx=(0, 12))

        # Footer controls
        ftr = ctk.CTkFrame(self.root, fg_color="transparent")
        ftr.pack(fill="x", padx=12, pady=(2, 10))
        self.pause_btn = ctk.CTkButton(
            ftr, text="Pause & Restore", command=self.toggle_pause, fg_color="#0891b2", hover_color="#0e7490", height=36
        )
        self.pause_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))
        ctk.CTkButton(
            ftr, text="Hide to Tray", command=self.hide_to_tray, fg_color="#1f2533", hover_color="#2d3548", height=36, width=110
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            ftr, text="Quit", command=self.quit_app, fg_color="#7f1d1d", hover_color="#991b1b", height=36, width=76
        ).pack(side="right")

        self._sync_widgets_from_settings()

    def _fit_window_height(self) -> None:
        """Size logical window height to fit all widgets cleanly regardless of DPI scaling."""
        self.root.update_idletasks()
        scale = float(self.root._get_window_scaling()) if hasattr(self.root, "_get_window_scaling") else 1.0
        req_logical = int((self.root.winfo_reqheight() / max(0.5, scale)) + 8)
        if req_logical != self._last_fit_h:
            self._last_fit_h = req_logical
            self.root.geometry(f"450x{max(580, req_logical)}")

    def _add_slider(
        self,
        parent: ctk.CTkFrame,
        label: str,
        lo: float,
        hi: float,
        cmd,
        steps: int | None = None,
    ) -> tuple[ctk.CTkLabel, ctk.CTkSlider]:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(4, 0))
        ctk.CTkLabel(row, text=label, font=("Segoe UI", 12), height=18, text_color=_TEXT).pack(side="left")
        val_lbl = ctk.CTkLabel(row, text="", font=("Consolas", 11), height=18, text_color=_CYAN)
        val_lbl.pack(side="right")
        sl = ctk.CTkSlider(
            parent,
            from_=lo,
            to=hi,
            number_of_steps=steps if steps is not None else 40,
            command=lambda _v: cmd(),
            progress_color=_CYAN,
            button_color=_TEXT,
        )
        sl.pack(fill="x", padx=12, pady=(1, 3))
        return val_lbl, sl

    def _init_preview_cells(self) -> None:
        self._ronin_cells = []
        cell_w, cell_h, gap = 25, 11, 3
        for r in range(6):
            row_ids = []
            for c in range(14):
                x0 = 8 + c * (cell_w + gap)
                y0 = 6 + r * (cell_h + gap)
                rid = self.preview_canvas.create_rectangle(x0, y0, x0 + cell_w, y0 + cell_h, fill="#11151f", outline="")
                row_ids.append(rid)
            self._ronin_cells.append(row_ids)

        self._asus_cells = []
        # 4 laptop KB zones + 4 lightbar zones on bottom preview strip
        for i in range(8):
            x0 = 8 + i * 49
            rid = self.preview_canvas.create_rectangle(x0, 94, x0 + 45, 106, fill="#11151f", outline="")
            self._asus_cells.append(rid)

    def _update_slider_labels(self) -> None:
        self.brightness_val.configure(text=f"{int(self.settings.brightness * 100)}%")
        self.vibrancy_val.configure(text=f"{self.settings.vibrancy:.2f}x")
        self.smooth_val.configure(text=f"{self.settings.smoothness:.2f}")
        self.floor_val.configure(text=f"{self.settings.dark_floor}")
        self.asus_trim_val.configure(text=f"{int(self.settings.asus_brightness * 100)}%")
        self.ronin_trim_val.configure(text=f"{int(self.settings.ronin_brightness * 100)}%")
        self.orgb_trim_val.configure(text=f"{int(self.settings.openrgb_brightness * 100)}%")

    def _sync_widgets_from_settings(self) -> None:
        self._sliders_updating = True
        try:
            self.brightness_sl.set(self.settings.brightness)
            self.vibrancy_sl.set(self.settings.vibrancy)
            self.smooth_sl.set(self.settings.smoothness)
            self.floor_sl.set(self.settings.dark_floor)
            self.asus_trim_sl.set(self.settings.asus_brightness)
            self.ronin_trim_sl.set(self.settings.ronin_brightness)
            self.orgb_trim_sl.set(self.settings.openrgb_brightness)
            self.asus_en_var.set(self.settings.asus_enabled)
            self.ronin_en_var.set(self.settings.ronin_enabled)
            self.orgb_en_var.set(self.settings.openrgb_enabled)
            self.crop_var.set(self.settings.black_bar_crop)
            self.pause_lock_var.set(self.settings.pause_on_lock)
            self.app_profiles_var.set(self.settings.app_profiles_enabled)
            self._update_slider_labels()
        finally:
            self._sliders_updating = False

    def _on_preset_selected(self, name: str) -> None:
        if name not in PRESETS:
            return
        base = PRESETS[name]
        self.settings = replace(
            base,
            monitor_index=self.settings.monitor_index,
            asus_enabled=self.settings.asus_enabled,
            ronin_enabled=self.settings.ronin_enabled,
            openrgb_enabled=self.settings.openrgb_enabled,
            asus_brightness=self.settings.asus_brightness,
            ronin_brightness=self.settings.ronin_brightness,
            openrgb_brightness=self.settings.openrgb_brightness,
            pause_on_lock=self.settings.pause_on_lock,
            app_profiles_enabled=self.settings.app_profiles_enabled,
            app_profiles=self.settings.app_profiles,
        )
        self._sync_widgets_from_settings()
        self.engine.update_settings(self.settings)
        save_user_settings(self.settings)
        if self._tray is not None:
            self._tray.update_menu()

    def _on_slider_change(self) -> None:
        if self._sliders_updating:
            return
        values = dict(
            brightness=round(float(self.brightness_sl.get()), 2),
            vibrancy=round(float(self.vibrancy_sl.get()), 2),
            smoothness=round(float(self.smooth_sl.get()), 2),
            dark_floor=int(round(float(self.floor_sl.get()))),
            asus_brightness=round(float(self.asus_trim_sl.get()), 2),
            ronin_brightness=round(float(self.ronin_trim_sl.get()), 2),
            openrgb_brightness=round(float(self.orgb_trim_sl.get()), 2),
            asus_enabled=bool(self.asus_en_var.get()),
            ronin_enabled=bool(self.ronin_en_var.get()),
            openrgb_enabled=bool(self.orgb_en_var.get()),
            black_bar_crop=bool(self.crop_var.get()),
            pause_on_lock=bool(self.pause_lock_var.get()),
            app_profiles_enabled=bool(self.app_profiles_var.get()),
        )
        preset_base = PRESETS.get(self.settings.preset)
        if preset_base is not None and any(values[field] != getattr(preset_base, field) for field in ("brightness", "vibrancy", "smoothness", "dark_floor", "asus_brightness", "ronin_brightness", "openrgb_brightness")):
            values["preset"] = "Custom"
        self.settings = replace(self.settings, **values)
        self._update_slider_labels()
        self.preset_seg.set(self.settings.preset)
        self.engine.update_settings(self.settings)
        save_user_settings(self.settings)

    def _on_install_drivers(self) -> None:
        if self._driver_installing:
            return
        self._driver_installing = True
        self._driver_status_msg = "Installing / starting OpenRGB universal drivers..."
        self.setup_driver_btn.configure(state="disabled", text="Working...")

        def _worker() -> None:
            ok, msg = install_openrgb_via_winget()
            if hasattr(self.engine, "refresh_discovery"):
                try:
                    self.engine.refresh_discovery()
                except Exception:
                    pass
            def _finish() -> None:
                if self._closing:
                    return
                self._driver_installing = False
                self._driver_status_msg = "" if ok else msg
                self.setup_driver_btn.configure(state="normal", text="Install / Start OpenRGB")
            try:
                self.root.after(0, _finish)
            except Exception:
                pass

        threading.Thread(target=_worker, name="ambisync-driver-setup", daemon=True).start()

    def _on_autostart_toggle(self) -> None:
        want = bool(self.autostart_var.get())
        if not set_autostart_enabled(want):
            self.autostart_var.set(is_autostart_enabled())

    def _on_monitor_change(self, label: str) -> None:
        monitors = list_monitors()
        idx = monitors.index(label) if label in monitors else 0
        self.settings = replace(self.settings, monitor_index=idx)
        self.engine.update_settings(self.settings)
        save_user_settings(self.settings)

    def _sync_pause_visuals(self) -> None:
        if self.engine.is_paused:
            self.pause_btn.configure(text="Resume Sync", fg_color="#059669")
        else:
            self.pause_btn.configure(text="Pause & Restore", fg_color="#0891b2")
        if self._tray is not None:
            self._tray.icon = create_tray_icon_image(paused=self.engine.is_paused)
            self._tray.update_menu()

    def toggle_pause(self) -> None:
        if self.engine.is_paused:
            self.engine.resume()
        else:
            self.engine.pause()
        self._sync_pause_visuals()

    def _on_win_lock(self) -> None:
        if not self._closing:
            try:
                self.root.after(0, self._apply_win_lock)
            except Exception:
                pass

    def _apply_win_lock(self) -> None:
        if self._closing:
            return
        self.engine.on_system_lock()
        self._sync_pause_visuals()

    def _on_win_unlock(self) -> None:
        if not self._closing:
            try:
                self.root.after(0, self._apply_win_unlock)
            except Exception:
                pass

    def _apply_win_unlock(self) -> None:
        if self._closing:
            return
        self.engine.on_system_unlock()
        self._sync_pause_visuals()

    def _on_win_hotkey(self) -> None:
        if not self._closing:
            try:
                self.root.after(0, self.toggle_pause)
            except Exception:
                pass

    def _start_tray(self) -> None:
        def select_preset(name: str):
            return lambda _icon, _item: self.root.after(0, lambda: self._tray_select_preset(name))

        menu = pystray.Menu(
            pystray.MenuItem("Show Controls", lambda _i, _m: self.root.after(0, self.show_window), default=True),
            pystray.MenuItem(
                lambda _i: "Resume Sync" if self.engine.is_paused else "Pause & Restore",
                lambda _i, _m: self.root.after(0, self.toggle_pause),
            ),
            pystray.Menu.SEPARATOR,
            *(
                pystray.MenuItem(
                    name,
                    select_preset(name),
                    checked=lambda _item, n=name: self.settings.preset == n,
                )
                for name in PRESETS
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit & Restore", lambda _i, _m: self.root.after(0, self.quit_app)),
        )
        self._tray = pystray.Icon("AmbiSync", create_tray_icon_image(False), "AmbiSync", menu)
        threading.Thread(target=self._tray.run, name="ambisync-tray", daemon=True).start()

    def _tray_select_preset(self, name: str) -> None:
        self.preset_seg.set(name)
        self._on_preset_selected(name)

    def hide_to_tray(self) -> None:
        self.root.withdraw()

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _on_signal(self, *_args) -> None:
        self._quit_requested = True
        self._safe_shutdown()

    def _refresh_ui_loop(self) -> None:
        if self._quit_requested:
            self.quit_app()
            return
        if self._closing:
            return
        self._ui_tick += 1
        if self._ui_tick % 30 == 0:
            monitors = list_monitors()
            if monitors != self._known_monitors:
                self._known_monitors = list(monitors)
                self.mon_menu.configure(values=monitors)
                sel_idx = min(self.settings.monitor_index, len(monitors) - 1)
                self.mon_menu.set(monitors[sel_idx])

        tel = self.engine.get_telemetry()
        self.fps_lbl.configure(
            text=("PAUSED" if tel.paused else f"{tel.fps:.1f} FPS · {tel.capture_backend}"),
            text_color=_AMBER if tel.paused else _CYAN,
        )
        if not self.settings.asus_enabled:
            asus_txt, asus_col = "○ ASUS Aura (Disabled)", _MUTED
        elif tel.asus_connected:
            asus_txt, asus_col = "● ASUS Aura (Active)", _GREEN
        else:
            asus_txt, asus_col = "○ ASUS Aura (Offline)", _RED
        self.asus_badge.configure(text=asus_txt, text_color=asus_col)

        if not self.settings.ronin_enabled:
            ronin_txt, ronin_col = "○ EVision / Ronin (Disabled)", _MUTED
        elif tel.ronin_connected:
            ronin_txt, ronin_col = "● EVision / Ronin (Per-Key)", _GREEN
        else:
            ronin_txt, ronin_col = "○ EVision / Ronin (Offline)", _RED
        self.ronin_badge.configure(text=ronin_txt, text_color=ronin_col)

        if not self.settings.openrgb_enabled:
            orgb_txt, orgb_col = "○ OpenRGB Universal (Disabled)", _MUTED
        elif tel.openrgb_connected:
            cnt = len(tel.openrgb_devices)
            orgb_txt, orgb_col = f"● OpenRGB ({cnt} device{'s' if cnt != 1 else ''})", _GREEN
        elif tel.openrgb_installed:
            orgb_txt, orgb_col = "○ OpenRGB (Ready / Start)", _AMBER
        else:
            orgb_txt, orgb_col = "○ OpenRGB (Not Installed)", _MUTED
        self.orgb_badge.configure(text=orgb_txt, text_color=orgb_col)

        show_driver_btn = self._driver_installing or tel.needs_openrgb_setup or (tel.openrgb_installed and not tel.openrgb_connected)
        if show_driver_btn and not self.setup_driver_btn.winfo_ismapped():
            self.setup_driver_btn.configure(
                text=("Start OpenRGB Server" if (tel.openrgb_installed and not self._driver_installing) else "Install / Start OpenRGB")
            )
            self.setup_driver_btn.pack(side="right")
        elif not show_driver_btn and self.setup_driver_btn.winfo_ismapped():
            self.setup_driver_btn.pack_forget()

        notices: list[str] = []
        if self._driver_status_msg:
            notices.append(self._driver_status_msg)
        elif tel.wireless_notice:
            notices.append(tel.wireless_notice)
        elif tel.needs_openrgb_setup and tel.discovery_summary:
            notices.append(f"External keyboard detected ({tel.discovery_summary}) — click Install / Start OpenRGB to sync it.")
        if tel.conflicts:
            notices.append(f"Conflicting RGB app running: {', '.join(tel.conflicts)} — Pause & Release or close it if colors flicker.")
        if tel.openrgb_overlap_detectors:
            notices.append("OpenRGB has native ASUS/EVision detectors enabled — open Drivers & Keys to prevent overlap.")
        if tel.ghelper_polling_conflict:
            notices.append("G-Helper Aura is in a polling mode — switch G-Helper to Static/Gradient to stop flicker.")
        if tel.sustained_black and not tel.paused:
            notices.append("Screen looks pure black (DRM stream? Disable browser hardware acceleration if needed).")
        if notices:
            self.notice_lbl.configure(text=" ".join(notices))
            if not self.notice_lbl.winfo_ismapped():
                self.notice_lbl.pack(fill="x", padx=12, pady=(0, 8))
                self._fit_window_height()
        elif self.notice_lbl.winfo_ismapped():
            self.notice_lbl.pack_forget()
            self._fit_window_height()

        if self.root.state() != "withdrawn":
            if tel.last_preview_grid is not None:
                g = tel.last_preview_grid
                for r in range(6):
                    for c in range(14):
                        cr, cg, cb = int(g[r, c, 0]), int(g[r, c, 1]), int(g[r, c, 2])
                        self.preview_canvas.itemconfig(self._ronin_cells[r][c], fill=f"#{cr:02x}{cg:02x}{cb:02x}")
            if tel.last_asus_zones is not None:
                z = tel.last_asus_zones
                for i in range(8):
                    zr, zg, zb = int(z[i, 0]), int(z[i, 1]), int(z[i, 2])
                    self.preview_canvas.itemconfig(self._asus_cells[i], fill=f"#{zr:02x}{zg:02x}{zb:02x}")

        self.root.after(66, self._refresh_ui_loop)

    def open_drivers_window(self) -> None:
        """Open the Devices, Drivers & Keyboard Chatter Diagnostics panel."""
        if self._drivers_win is not None and self._drivers_win.winfo_exists():
            self._drivers_win.lift()
            self._drivers_win.focus_force()
            return

        win = ctk.CTkToplevel(self.root)
        win.title("AmbiSync — Devices, Drivers & Key Tester")
        win.geometry("470x580")
        win.resizable(False, False)
        win.configure(fg_color=_BG)
        self._drivers_win = win

        def _close_modal() -> None:
            self._drivers_win = None
            try:
                win.destroy()
            except Exception:
                pass

        win.protocol("WM_DELETE_WINDOW", _close_modal)

        tel = self.engine.get_telemetry()
        # 1) Detected Hardware & Conflict Status
        card1 = ctk.CTkFrame(win, fg_color=_CARD, corner_radius=12, border_width=1, border_color=_LINE)
        card1.pack(fill="x", padx=12, pady=(12, 8))
        ctk.CTkLabel(card1, text="DETECTED KEYBOARDS & DRIVER STATUS", font=("Segoe UI", 10, "bold"), text_color=_MUTED).pack(
            anchor="w", padx=12, pady=(8, 4)
        )
        if tel.detected_devices:
            dev_lines = [f"• {d.name} ({d.vid:04X}:{d.pid:04X}) — {d.backend}" for d in tel.detected_devices]
        else:
            dev_lines = ["• No native/OpenRGB keyboards detected yet."]
        if tel.conflicts:
            dev_lines.append(f"⚠ Conflicting RGB Software: {', '.join(tel.conflicts)}")
        if tel.openrgb_overlap_detectors:
            dev_lines.append(f"⚠ OpenRGB Overlap: {', '.join(tel.openrgb_overlap_detectors)}")
        if tel.wireless_notice:
            dev_lines.append(f"⚠ {tel.wireless_notice}")
        if self._win_events.hotkey_label:
            dev_lines.append(f"• Global Pause/Resume Hotkey: {self._win_events.hotkey_label}")
        dev_info_lbl = ctk.CTkLabel(
            card1, text="\n".join(dev_lines), font=("Segoe UI", 11), text_color=_TEXT, justify="left", wraplength=425
        )
        dev_info_lbl.pack(anchor="w", padx=12, pady=(0, 8))

        btn_row = ctk.CTkFrame(card1, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 6))
        ctk.CTkButton(
            btn_row, text="Install / Start OpenRGB", command=self._on_install_drivers, height=28, width=148, fg_color="#1d4ed8"
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            btn_row, text="Open OpenRGB UI", command=open_openrgb_gui, height=28, width=124, fg_color="#1f2533"
        ).pack(side="left", padx=(0, 6))
        release_btn = ctk.CTkButton(
            btn_row,
            text=("Resume Sync" if self.engine.is_paused else "Release to Vendor App"),
            height=28,
            fg_color="#0891b2",
        )
        def _toggle_release() -> None:
            self.toggle_pause()
            release_btn.configure(text=("Resume Sync" if self.engine.is_paused else "Release to Vendor App"))
        release_btn.configure(command=_toggle_release)
        release_btn.pack(side="right", expand=True, fill="x")

        if tel.openrgb_overlap_detectors:
            def _fix_overlap() -> None:
                ok = disable_openrgb_native_detectors(
                    asus_native=any(d.kind == "asus_aura" for d in tel.detected_devices),
                    evision_native=any(d.kind == "evision_v2" for d in tel.detected_devices),
                )
                if hasattr(self.engine, "refresh_discovery"):
                    self.engine.refresh_discovery()
                dev_info_lbl.configure(
                    text="\n".join(dev_lines) + (
                        "\n✓ Updated OpenRGB.json (restart OpenRGB to apply)." if ok else "\n✗ Could not update OpenRGB.json."
                    )
                )
            ctk.CTkButton(
                card1,
                text="Prevent OpenRGB Duplicate-Owner Overlap",
                command=_fix_overlap,
                height=26,
                fg_color="#7c2d12",
                hover_color="#9a3412",
            ).pack(fill="x", padx=12, pady=(0, 10))

        # 2) EVision / Ronin On-board Hardware Controls
        card2 = ctk.CTkFrame(win, fg_color=_CARD, corner_radius=12, border_width=1, border_color=_LINE)
        card2.pack(fill="x", padx=12, pady=(0, 8))
        ctk.CTkLabel(card2, text="EVISION / RONIN ON-BOARD DRIVER SETTINGS", font=("Segoe UI", 10, "bold"), text_color=_MUTED).pack(
            anchor="w", padx=12, pady=(8, 4)
        )
        winlock_var = ctk.BooleanVar(value=False)
        wasd_var = ctk.BooleanVar(value=False)
        debounce_var = ctk.StringVar(value="0 (Fast)")
        status_hw_lbl = ctk.CTkLabel(card2, text="Click 'Read Current' if an EVision keyboard is connected via USB.", font=("Segoe UI", 11), text_color=_MUTED)

        row_sw = ctk.CTkFrame(card2, fg_color="transparent")
        row_sw.pack(fill="x", padx=12, pady=(2, 6))
        ctk.CTkCheckBox(row_sw, text="Win-Key Lock", variable=winlock_var, checkbox_width=18, checkbox_height=18).pack(side="left", padx=(0, 14))
        ctk.CTkCheckBox(row_sw, text="Swap WASD ↔ Arrows", variable=wasd_var, checkbox_width=18, checkbox_height=18).pack(side="left")

        row_db = ctk.CTkFrame(card2, fg_color="transparent")
        row_db.pack(fill="x", padx=12, pady=(0, 6))
        ctk.CTkLabel(row_db, text="Anti-Chatter Debounce:", font=("Segoe UI", 11), text_color=_TEXT).pack(side="left")
        ctk.CTkOptionMenu(
            row_db,
            values=["0 (Fast)", "1", "2 (Balanced)", "3", "4 (Anti-Chatter)"],
            variable=debounce_var,
            width=145,
            fg_color="#1d2230",
        ).pack(side="right")

        def _read_hw() -> None:
            prof = self.engine.read_ronin_hardware() if hasattr(self.engine, "read_ronin_hardware") else None
            if prof is None:
                status_hw_lbl.configure(text="No EVision USB keyboard available (check USB cable).", text_color=_AMBER)
                return
            winlock_var.set(prof.lock_win)
            wasd_var.set(prof.key_wasd)
            opts_map = {0: "0 (Fast)", 1: "1", 2: "2 (Balanced)", 3: "3", 4: "4 (Anti-Chatter)"}
            debounce_var.set(opts_map.get(prof.hit_delay, "0 (Fast)"))
            status_hw_lbl.configure(
                text=f"Loaded: mode={prof.light_mode}, NKRO={prof.six_key_no_conflict}, debounce={prof.hit_delay}",
                text_color=_GREEN,
            )

        def _apply_hw(reset_wave: bool = False) -> None:
            delay_val = int(debounce_var.get().split()[0])
            ok = (
                self.engine.apply_ronin_hardware(
                    lock_win=bool(winlock_var.get()),
                    key_wasd=bool(wasd_var.get()),
                    hit_delay=delay_val,
                    light_mode=1 if reset_wave else None,
                )
                if hasattr(self.engine, "apply_ronin_hardware")
                else False
            )
            status_hw_lbl.configure(
                text="Applied onboard settings cleanly." if ok else "Failed — ensure EVision keyboard is plugged in over USB.",
                text_color=_GREEN if ok else _RED,
            )

        row_hw_btn = ctk.CTkFrame(card2, fg_color="transparent")
        row_hw_btn.pack(fill="x", padx=12, pady=(2, 4))
        ctk.CTkButton(row_hw_btn, text="Read Current", command=_read_hw, height=26, width=105, fg_color="#1f2533").pack(side="left", padx=(0, 6))
        ctk.CTkButton(row_hw_btn, text="Apply Settings", command=lambda: _apply_hw(False), height=26, width=115, fg_color="#0891b2").pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkButton(row_hw_btn, text="Reset Onboard Wave", command=lambda: _apply_hw(True), height=26, fg_color="#374151").pack(
            side="right", expand=True, fill="x"
        )
        status_hw_lbl.pack(anchor="w", padx=12, pady=(2, 8))

        # 3) Live Key-Press & Anti-Chatter Diagnostic
        card3 = ctk.CTkFrame(win, fg_color=_CARD, corner_radius=12, border_width=1, border_color=_LINE)
        card3.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        hdr3 = ctk.CTkFrame(card3, fg_color="transparent")
        hdr3.pack(fill="x", padx=12, pady=(8, 4))
        ctk.CTkLabel(hdr3, text="LIVE KEY-PRESS & CHATTER TESTER", font=("Segoe UI", 10, "bold"), text_color=_MUTED).pack(side="left")

        stats_lbl = ctk.CTkLabel(card3, text="Active: 0  |  Peak Simultaneous: 0  |  Chatter (<25ms): 0", font=("Consolas", 11), text_color=_CYAN)
        last_lbl = ctk.CTkLabel(card3, text="Ready — type in the box above to check key latency & switch bounce.", font=("Consolas", 11), text_color=_TEXT)

        placeholder = "Click here & type (e.g. 'with worked keyboard') to test keys...\n"
        test_box = ctk.CTkTextbox(card3, height=70, fg_color="#080a0f", border_width=1, border_color=_LINE, font=("Consolas", 11))
        test_box.insert("1.0", placeholder)
        cleared_placeholder = [False]

        def _update_key_ui(st: KeyTestState) -> None:
            chat_suffix = f" ({', '.join(st.chatter_keys)})" if st.chatter_keys else ""
            stats_lbl.configure(
                text=f"Active: {st.active_count}  |  Peak NKRO: {st.peak_simultaneous}  |  Chatter: {st.chatter_count}{chat_suffix}",
                text_color=_RED if st.chatter_count > 0 else _CYAN,
            )
            last_lbl.configure(text=st.last_event)

        def _on_focus(_ev) -> None:
            if not cleared_placeholder[0]:
                cleared_placeholder[0] = True
                test_box.delete("1.0", "end")

        def _on_kp(ev) -> None:
            key_id = f"key:{getattr(ev, 'scancode', 0) or ev.keycode}"
            _update_key_ui(self._key_tracker.on_press(ev.keysym, identity=key_id))

        def _on_kr(ev) -> None:
            key_id = f"key:{getattr(ev, 'scancode', 0) or ev.keycode}"
            _update_key_ui(self._key_tracker.on_release(ev.keysym, identity=key_id))

        def _reset_tester() -> None:
            cleared_placeholder[0] = True
            test_box.delete("1.0", "end")
            _update_key_ui(self._key_tracker.reset())

        ctk.CTkButton(hdr3, text="Clear", command=_reset_tester, height=22, width=56, fg_color="#1f2533").pack(side="right")
        test_box.bind("<FocusIn>", _on_focus)
        test_box.bind("<KeyPress>", _on_kp)
        test_box.bind("<KeyRelease>", _on_kr)
        test_box.pack(fill="x", padx=12, pady=(2, 6))
        last_lbl.pack(anchor="w", padx=12, pady=(0, 2))
        stats_lbl.pack(anchor="w", padx=12, pady=(0, 8))

        win.update_idletasks()
        scale = float(win._get_window_scaling()) if hasattr(win, "_get_window_scaling") else 1.0
        req_h = int((win.winfo_reqheight() / max(0.5, scale)) + 12)
        win.geometry(f"470x{max(540, req_h)}")

    def _safe_shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            self._win_events.stop()
        except Exception:
            pass
        if self._drivers_win is not None:
            try:
                self._drivers_win.destroy()
            except Exception:
                pass
            self._drivers_win = None
        try:
            self.engine.stop()
        except Exception:
            pass
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:
                pass

    def quit_app(self) -> None:
        self._safe_shutdown()
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        self.engine.start()
        self._win_events.start()
        self._start_tray()
        if self._start_minimized:
            self.root.withdraw()
        self.root.after(80, self._refresh_ui_loop)
        self.root.mainloop()

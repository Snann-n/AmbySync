"""Compact dark control window and Windows system tray UI for AmbiSync."""

from __future__ import annotations

import atexit
from pathlib import Path
import signal
import threading
import tkinter as tk
from dataclasses import replace

import customtkinter as ctk
from PIL import Image, ImageDraw
import pystray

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
from ambisync.discovery import install_openrgb_via_winget
from ambisync.engine import AmbiSyncEngine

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
            values=list(PRESETS.keys()),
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
            text="Start at Windows Login (Tray)",
            variable=self.autostart_var,
            command=self._on_autostart_toggle,
            progress_color="#0891b2",
        )
        self.autostart_sw.pack(side="left")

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

    def _sync_widgets_from_settings(self) -> None:
        self._sliders_updating = True
        try:
            self.brightness_sl.set(self.settings.brightness)
            self.vibrancy_sl.set(self.settings.vibrancy)
            self.smooth_sl.set(self.settings.smoothness)
            self.floor_sl.set(self.settings.dark_floor)
            self.asus_trim_sl.set(self.settings.asus_brightness)
            self.ronin_trim_sl.set(self.settings.ronin_brightness)
            self.asus_en_var.set(self.settings.asus_enabled)
            self.ronin_en_var.set(self.settings.ronin_enabled)
            self.orgb_en_var.set(self.settings.openrgb_enabled)
            self.crop_var.set(self.settings.black_bar_crop)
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
        )
        self._sync_widgets_from_settings()
        self.engine.update_settings(self.settings)
        save_user_settings(self.settings)
        if self._tray is not None:
            self._tray.update_menu()

    def _on_slider_change(self) -> None:
        if self._sliders_updating:
            return
        self.settings = replace(
            self.settings,
            brightness=round(float(self.brightness_sl.get()), 2),
            vibrancy=round(float(self.vibrancy_sl.get()), 2),
            smoothness=round(float(self.smooth_sl.get()), 2),
            dark_floor=int(round(float(self.floor_sl.get()))),
            asus_brightness=round(float(self.asus_trim_sl.get()), 2),
            ronin_brightness=round(float(self.ronin_trim_sl.get()), 2),
            asus_enabled=bool(self.asus_en_var.get()),
            ronin_enabled=bool(self.ronin_en_var.get()),
            openrgb_enabled=bool(self.orgb_en_var.get()),
            black_bar_crop=bool(self.crop_var.get()),
        )
        self._update_slider_labels()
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

    def toggle_pause(self) -> None:
        if self.engine.is_paused:
            self.engine.resume()
            self.pause_btn.configure(text="Pause & Restore", fg_color="#0891b2")
        else:
            self.engine.pause()
            self.pause_btn.configure(text="Resume Sync", fg_color="#059669")
        if self._tray is not None:
            self._tray.icon = create_tray_icon_image(paused=self.engine.is_paused)
            self._tray.update_menu()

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
        elif tel.needs_openrgb_setup and tel.discovery_summary:
            notices.append(f"External keyboard detected ({tel.discovery_summary}) — click Install / Start OpenRGB to sync it.")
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

    def _safe_shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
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
        self._start_tray()
        if self._start_minimized:
            self.root.withdraw()
        self.root.after(80, self._refresh_ui_loop)
        self.root.mainloop()

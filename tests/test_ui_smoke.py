from pathlib import Path
from unittest.mock import patch

from ambisync.config import PRESETS, SyncSettings
from ambisync.discovery import DetectedDevice
from ambisync.ui import AmbiSyncApp, KeyTestTracker, create_tray_icon_image, ensure_app_icon


def test_tray_icon_renders_active_and_paused(tmp_path: Path):
    active = create_tray_icon_image(paused=False)
    paused = create_tray_icon_image(paused=True)
    assert active.size == (64, 64)
    assert paused.size == (64, 64)
    assert active.tobytes() != paused.tobytes()
    ico = ensure_app_icon(tmp_path / "ambisync.ico")
    assert ico is not None and ico.exists() and ico.stat().st_size > 0


def test_ui_layout_footer_buttons_unclipped_and_notice_reflows(tmp_path: Path):
    class _StubEngine:
        def __init__(self, settings):
            self.is_paused = False
            self.stopped = False
            self.updated: list[SyncSettings] = []

        def start(self):
            pass

        def update_settings(self, s):
            self.updated.append(s)

        def pause(self):
            self.is_paused = True

        def resume(self):
            self.is_paused = False

        def stop(self):
            self.stopped = True

        def get_telemetry(self):
            from ambisync.engine import EngineTelemetry
            return EngineTelemetry(
                fps=45.0,
                paused=self.is_paused,
                asus_connected=True,
                ronin_connected=True,
                sustained_black=True,
                capture_backend="DXGI",
                ghelper_polling_conflict=True,
                last_preview_grid=None,
                last_asus_zones=None,
                openrgb_connected=False,
                openrgb_devices=(),
                needs_openrgb_setup=True,
                openrgb_installed=False,
                discovery_summary="Razer Huntsman V2",
                detected_devices=(
                    DetectedDevice("asus_aura", "N-KEY Device", 0x0B05, 0x19B6, "Native Direct HID", False),
                    DetectedDevice("external_keyboard", "Razer Huntsman V2", 0x1532, 0x028A, "Needs OpenRGB", True),
                ),
                conflicts=("SignalRGB",),
                wireless_notice="",
            )

    monitors_seq = [["Display 1 (1920,1200)"], ["Display 1 (1920,1200)", "Display 2 (2560,1440)"]]
    mon_calls = 0

    def fake_monitors():
        nonlocal mon_calls
        res = monitors_seq[min(mon_calls, len(monitors_seq) - 1)]
        mon_calls += 1
        return res

    with patch("ambisync.ui.AmbiSyncEngine", _StubEngine), patch(
        "ambisync.ui.list_monitors", side_effect=fake_monitors
    ), patch("ambisync.ui.load_user_settings", return_value=PRESETS["Anime"]), patch(
        "ambisync.ui.save_user_settings"
    ), patch("ambisync.ui.is_autostart_enabled", return_value=False):
        app = AmbiSyncApp(start_minimized=False)
        try:
            app.root.update_idletasks()
            app.root.update()
            assert app.pause_btn.winfo_height() >= 30
            assert (app.pause_btn.winfo_rooty() + app.pause_btn.winfo_height()) <= (
                app.root.winfo_rooty() + app.root.winfo_height()
            )

            # Preset changes must preserve per-device toggles & brightness trims
            app.ronin_en_var.set(False)
            app.ronin_trim_sl.set(0.6)
            app._on_slider_change()
            app._on_preset_selected("Cinema")
            assert app.settings.ronin_enabled is False
            assert abs(app.settings.ronin_brightness - 0.6) < 0.05

            # Trigger notices + monitor hot-plug refresh
            app._ui_tick = 29
            app._refresh_ui_loop()
            app.root.update_idletasks()
            app.root.update()
            assert app.notice_lbl.winfo_ismapped()
            assert app.setup_driver_btn.winfo_ismapped()
            assert app._known_monitors == monitors_seq[1]
            assert app.pause_btn.winfo_height() >= 30
            assert (app.pause_btn.winfo_rooty() + app.pause_btn.winfo_height()) <= (
                app.root.winfo_rooty() + app.root.winfo_height()
            )
            # Open Devices & Drivers modal cleanly and verify it closes without errors
            app.open_drivers_window()
            app.root.update_idletasks()
            assert app._drivers_win is not None and app._drivers_win.winfo_exists()
        finally:
            app.quit_app()
            assert app.engine.stopped is True


def test_key_test_tracker_detects_chatter_and_nkro_peak():
    tracker = KeyTestTracker(chatter_threshold_ms=25.0)
    # Normal W press/release
    st1 = tracker.on_press("w", now=1.000)
    assert st1.peak_simultaneous == 1
    assert st1.chatter_count == 0
    tracker.on_release("w", now=1.080)

    # Multi-key NKRO chord (a + s + d simultaneously)
    tracker.on_press("a", now=2.000)
    tracker.on_press("s", now=2.010)
    st_chord = tracker.on_press("d", now=2.020)
    assert st_chord.peak_simultaneous == 3

    # Release d and double-press d within 10ms -> switch chatter!
    tracker.on_release("d", now=2.100)
    st_chat = tracker.on_press("d", now=2.110)
    assert st_chat.chatter_count == 1
    assert "d" in st_chat.chatter_keys


def test_key_test_tracker_uses_physical_key_identity_across_shifted_keysym():
    tracker = KeyTestTracker()
    tracker.on_press("!", now=1.0, identity="key:49")
    released = tracker.on_release("1", now=1.05, identity="key:49")
    assert released.active_count == 0
    tracker.on_press("A", now=2.0, identity="key:30")
    repeated = tracker.on_press("a", now=2.01, identity="key:30")
    assert repeated.active_count == 1

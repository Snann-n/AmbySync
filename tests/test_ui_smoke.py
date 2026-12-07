from unittest.mock import patch

from ambisync.config import GHelperState
from ambisync.ui import AmbiSyncApp, create_tray_icon_image


def test_tray_icon_renders_active_and_paused():
    active = create_tray_icon_image(paused=False)
    paused = create_tray_icon_image(paused=True)
    assert active.size == (64, 64)
    assert paused.size == (64, 64)
    assert active.tobytes() != paused.tobytes()


def test_ui_layout_footer_buttons_unclipped_and_notice_reflows():
    class _StubEngine:
        def __init__(self, settings):
            self.is_paused = False
            self.stopped = False

        def start(self):
            pass

        def update_settings(self, s):
            pass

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
            )

    with patch("ambisync.ui.AmbiSyncEngine", _StubEngine), patch(
        "ambisync.ui.list_monitors", return_value=["Display 1 (1920,1200)"]
    ):
        app = AmbiSyncApp(start_minimized=False)
        try:
            app.root.update_idletasks()
            app.root.update()
            assert app.pause_btn.winfo_height() >= 30
            assert (app.pause_btn.winfo_rooty() + app.pause_btn.winfo_height()) <= (
                app.root.winfo_rooty() + app.root.winfo_height()
            )

            # Trigger both G-Helper + DRM notices via refresh loop and verify buttons remain visible
            app._refresh_ui_loop()
            app.root.update_idletasks()
            app.root.update()
            assert app.notice_lbl.winfo_ismapped()
            assert app.pause_btn.winfo_height() >= 30
            assert (app.pause_btn.winfo_rooty() + app.pause_btn.winfo_height()) <= (
                app.root.winfo_rooty() + app.root.winfo_height()
            )
        finally:
            app.quit_app()
            assert app.engine.stopped is True

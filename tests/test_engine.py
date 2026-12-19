import time
from dataclasses import replace

import numpy as np

from ambisync.config import PRESETS, GHelperState
from ambisync.engine import AmbiSyncEngine


class _FakeCapturer:
    def __init__(self, frames: list[np.ndarray | None | Exception]) -> None:
        self._frames = list(frames)
        self._idx = 0
        self.reinit_calls = 0
        self.closed = False

    def grab(self) -> np.ndarray | None:
        item = self._frames[min(self._idx, len(self._frames) - 1)]
        self._idx += 1
        if isinstance(item, Exception):
            raise item
        return item

    def reinit(self) -> None:
        self.reinit_calls += 1

    def close(self) -> None:
        self.closed = True


class _FakeAsus:
    def __init__(self) -> None:
        self.connected = False
        self.frames: list[np.ndarray] = []
        self.restored_states: list[GHelperState | None] = []

    @property
    def is_connected(self) -> bool:
        return self.connected

    def connect(self) -> bool:
        self.connected = True
        return True

    def send_zones(self, zones_8: np.ndarray) -> bool:
        self.frames.append(zones_8.copy())
        return True

    def restore_and_close(self, state: GHelperState | None = None) -> None:
        self.connected = False
        self.restored_states.append(state)


class _FakeRonin:
    def __init__(self, delay_s: float = 0.0) -> None:
        self.connected = False
        self.delay_s = delay_s
        self.frames: list[np.ndarray] = []
        self.restore_count = 0

    @property
    def is_connected(self) -> bool:
        return self.connected

    def connect(self) -> bool:
        self.connected = True
        return True

    def send_grid(self, grid_6x14: np.ndarray) -> bool:
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        self.frames.append(grid_6x14.copy())
        return True

    def restore_and_close(self) -> None:
        self.connected = False
        self.restore_count += 1


def test_engine_dispatches_latest_frames_and_recovers_from_capture_error():
    frame_red = np.full((36, 64, 3), [220, 20, 20], dtype=np.uint8)
    cap = _FakeCapturer([None, RuntimeError("DXGI reset"), frame_red])
    asus = _FakeAsus()
    ronin = _FakeRonin(delay_s=0.03)

    engine = AmbiSyncEngine(
        settings=replace(PRESETS["Anime"], target_fps=60),
        capturer_factory=lambda idx: cap,
        asus_driver=asus,
        ronin_driver=ronin,
        ghelper_state=GHelperState(aura_mode=24),
    )
    engine.start()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and (len(asus.frames) < 2 or len(ronin.frames) < 1):
        time.sleep(0.02)

    tel = engine.get_telemetry()
    assert tel.asus_connected is True
    assert tel.ronin_connected is True
    assert cap.reinit_calls >= 1
    assert len(asus.frames) >= 2
    assert len(ronin.frames) >= 1

    engine.stop()
    assert cap.closed is True
    assert len(asus.restored_states) == 1
    assert ronin.restore_count == 1


def test_per_app_profiles_switch_pause_and_restore_manual_preset(monkeypatch):
    from ambisync import engine as engine_module

    settings = replace(PRESETS["Anime"], app_profiles_enabled=True,
                       app_profiles={"vlc.exe": "Chill", "mpv.exe": "pause"})
    engine = AmbiSyncEngine(settings=settings, asus_driver=_FakeAsus(), ronin_driver=_FakeRonin())
    foreground = ["vlc.exe"]
    monkeypatch.setattr(engine_module, "get_foreground_process_name", lambda: foreground[0])
    paused = [False]
    engine.pause = lambda: paused.__setitem__(0, True)
    engine.resume = lambda: paused.__setitem__(0, False)

    engine._check_app_profile()
    assert engine._settings.preset == "Chill"
    foreground[0] = "mpv.exe"
    engine._last_app_check = 0
    engine._check_app_profile()
    assert paused[0] is True
    foreground[0] = "explorer.exe"
    engine._last_app_check = 0
    engine._check_app_profile()
    assert paused[0] is False
    assert engine._settings.preset == "Anime"


def test_engine_pause_and_resume_restores_and_reconnects():
    frame_cyan = np.full((36, 64, 3), [10, 200, 240], dtype=np.uint8)
    cap = _FakeCapturer([frame_cyan])
    asus = _FakeAsus()
    ronin = _FakeRonin()

    engine = AmbiSyncEngine(
        settings=PRESETS["Anime"],
        capturer_factory=lambda idx: cap,
        asus_driver=asus,
        ronin_driver=ronin,
        ghelper_state=GHelperState(aura_mode=24),
    )
    engine.start()
    time.sleep(0.15)

    engine.pause()
    assert len(asus.restored_states) == 1
    assert ronin.restore_count == 1
    assert engine.is_paused is True

    engine.resume()
    time.sleep(0.15)
    assert engine.is_paused is False
    assert asus.is_connected is True
    assert ronin.is_connected is True

    engine.stop()
    assert len(asus.restored_states) == 2
    assert ronin.restore_count == 2


def test_engine_monitor_switch_and_partial_disconnect_reconnect():
    created_monitors = []
    frame_a = np.full((36, 64, 3), [50, 180, 220], dtype=np.uint8)

    class _CountingCap(_FakeCapturer):
        def __init__(self, idx):
            super().__init__([frame_a])
            created_monitors.append(idx)

    class _DropOnceRonin(_FakeRonin):
        def __init__(self):
            super().__init__()
            self.calls = 0

        def send_grid(self, grid_6x14: np.ndarray) -> bool:
            self.calls += 1
            if self.calls == 1:
                self.connected = False
                return False
            return super().send_grid(grid_6x14)

    asus = _FakeAsus()
    ronin = _DropOnceRonin()
    engine = AmbiSyncEngine(
        settings=PRESETS["Anime"],
        capturer_factory=_CountingCap,
        asus_driver=asus,
        ronin_driver=ronin,
        ghelper_state=GHelperState(aura_mode=24),
    )
    engine.start()
    time.sleep(0.15)
    # Switch monitor while running; capturer must recreate on capture thread
    engine.update_settings(replace(PRESETS["Anime"], monitor_index=1))
    time.sleep(0.15)
    assert created_monitors == [0, 1]
    assert len(asus.frames) >= 2  # ASUS kept syncing even when Ronin dropped once

    # Rapid pause/resume must not throw or leave devices disconnected
    for _ in range(3):
        engine.pause()
        engine.resume()
    time.sleep(0.1)
    assert asus.is_connected is True
    engine.stop()


def test_engine_per_device_toggles_brightness_trims_and_backend_refresh():
    frame = np.full((36, 64, 3), [200, 100, 50], dtype=np.uint8)

    class _FailoverCap:
        def __init__(self, _idx):
            self.backend_name = "DXGI"

        def grab(self):
            self.backend_name = "GDI"
            return frame

        def reinit(self):
            pass

        def close(self):
            pass

    asus = _FakeAsus()
    ronin = _FakeRonin()
    settings = replace(PRESETS["Anime"], asus_brightness=0.5, ronin_brightness=0.5, ronin_enabled=False)
    engine = AmbiSyncEngine(
        settings=settings,
        capturer_factory=_FailoverCap,
        asus_driver=asus,
        ronin_driver=ronin,
        ghelper_state=GHelperState(aura_mode=24),
    )
    engine.start()
    time.sleep(0.18)
    tel = engine.get_telemetry()
    assert tel.capture_backend == "GDI"
    assert tel.asus_connected is True
    assert tel.ronin_connected is False
    assert len(asus.frames) >= 1
    assert len(ronin.frames) == 0

    # Re-enable Ronin while running and verify it connects and receives trimmed frames
    asus_peak_trimmed = int(asus.frames[-1].max())
    engine.update_settings(replace(settings, ronin_enabled=True, asus_brightness=1.0))
    time.sleep(0.22)
    assert engine.get_telemetry().ronin_connected is True
    assert len(ronin.frames) >= 1
    assert int(asus.frames[-1].max()) > asus_peak_trimmed
    assert int(ronin.frames[-1].max()) < int(asus.frames[-1].max())

    engine.stop()


def test_engine_openrgb_universal_slot_and_discovery_banner():
    from ambisync.discovery import DetectedDevice, DiscoverySnapshot

    frame = np.full((36, 64, 3), [30, 140, 240], dtype=np.uint8)
    cap = _FakeCapturer([frame])
    orgb = _FakeRonin()
    orgb.device_names = ("Razer Huntsman V2",)

    snap = DiscoverySnapshot(
        devices=(DetectedDevice("external_keyboard", "Razer Huntsman V2", 0x1532, 0x028A, "OpenRGB SDK", False),),
        openrgb_installed=True,
        openrgb_running=True,
        needs_openrgb_setup=False,
        summary="Razer Huntsman V2",
    )
    engine = AmbiSyncEngine(
        settings=replace(PRESETS["Anime"], asus_enabled=False, ronin_enabled=False, openrgb_enabled=True, openrgb_brightness=0.5),
        capturer_factory=lambda _i: cap,
        asus_driver=_FakeAsus(),
        ronin_driver=_FakeRonin(),
        openrgb_driver=orgb,
        ghelper_state=GHelperState(aura_mode=24),
        discovery_fn=lambda _n: snap,
    )
    engine.start()
    time.sleep(0.18)
    tel = engine.get_telemetry()
    assert tel.openrgb_connected is True
    assert tel.openrgb_devices == ("Razer Huntsman V2",)
    assert tel.discovery_summary == "Razer Huntsman V2"
    assert len(orgb.frames) >= 1
    engine.stop()
    assert orgb.restore_count == 1


def test_engine_does_not_relaunch_openrgb_after_first_session_attempt():
    from unittest.mock import patch

    from ambisync.discovery import DetectedDevice, DiscoverySnapshot

    snap = DiscoverySnapshot(
        devices=(DetectedDevice("external_keyboard", "External", 1, 2, "Needs OpenRGB", True),),
        openrgb_installed=True, openrgb_running=False, needs_openrgb_setup=False, summary="External",
    )
    engine = AmbiSyncEngine(settings=PRESETS["Anime"], asus_driver=_FakeAsus(), ronin_driver=_FakeRonin(),
                            discovery_fn=lambda _names: snap)
    with patch("ambisync.engine.launch_openrgb_server", return_value=False) as launch:
        engine.refresh_discovery()
        engine.refresh_discovery()
    launch.assert_called_once_with(wait_s=2.0)


def test_engine_system_lock_unlock_respects_manual_pause():
    frame = np.full((36, 64, 3), [80, 120, 200], dtype=np.uint8)
    cap = _FakeCapturer([frame])
    asus = _FakeAsus()
    ronin = _FakeRonin()
    engine = AmbiSyncEngine(
        settings=replace(PRESETS["Anime"], pause_on_lock=True),
        capturer_factory=lambda _i: cap,
        asus_driver=asus,
        ronin_driver=ronin,
        ghelper_state=GHelperState(aura_mode=24),
    )
    engine.start()
    time.sleep(0.12)

    # Lock pauses and restores; unlock resumes
    engine.on_system_lock()
    assert engine.is_paused is True
    engine.on_system_unlock()
    assert engine.is_paused is False

    # Manual pause must NOT be overridden by subsequent unlock event
    engine.pause()
    engine.on_system_lock()
    engine.on_system_unlock()
    assert engine.is_paused is True

    engine.stop()

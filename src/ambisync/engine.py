"""Decoupled capture-to-HID synchronization orchestrator for ASUS & EvoFox Ronin."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

import numpy as np

from ambisync.capture import ScreenCapturer
from ambisync.color_engine import ColorPipeline
from ambisync.config import PRESETS, GHelperState, SyncSettings, read_ghelper_state
from ambisync.discovery import DetectedDevice, DiscoverySnapshot, discover_hardware, launch_openrgb_server
from ambisync.drivers.asus_aura import AsusAuraDriver
from ambisync.drivers.evofox_ronin import EvoFoxRoninDriver, RoninHardwareProfile
from ambisync.drivers.openrgb_driver import OpenRGBDriver
from ambisync.win_events import get_foreground_process_name

_log = logging.getLogger("ambisync.engine")


class _Capturer(Protocol):
    def grab(self) -> np.ndarray | None: ...
    def reinit(self) -> None: ...
    def close(self) -> None: ...


class _DeviceSlot:
    """Single-slot non-blocking HID writer thread owning connect/send/restore lifecycle."""

    def __init__(
        self,
        name: str,
        send_fn: Callable[[np.ndarray], bool],
        connect_fn: Callable[[], bool],
        is_connected_fn: Callable[[], bool],
        restore_fn: Callable[[], None],
        initial_enabled: bool = True,
    ) -> None:
        self.name = name
        self._send_fn = send_fn
        self._connect_fn = connect_fn
        self._is_connected_fn = is_connected_fn
        self._restore_fn = restore_fn
        self._cond = threading.Condition()
        self._latest: np.ndarray | None = None
        self._paused = False
        self._enabled = initial_enabled
        self._stopping = False
        self._pause_done = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_retry_ts = -10.0

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stopping = False
        self._paused = False
        self._pause_done.clear()
        self._thread = threading.Thread(target=self._run, name=f"ambisync-{self.name}", daemon=True)
        self._thread.start()

    def publish(self, frame: np.ndarray) -> None:
        with self._cond:
            if self._paused or (not self._enabled) or self._stopping:
                return
            self._latest = frame
            self._cond.notify()

    def set_paused(self, paused: bool) -> None:
        with self._cond:
            self._paused = paused
            if paused:
                self._latest = None
                self._pause_done.clear()
            self._cond.notify()

    def set_enabled(self, enabled: bool) -> None:
        with self._cond:
            self._enabled = enabled
            if not enabled:
                self._latest = None
            self._cond.notify()

    def wait_paused(self, timeout: float = 2.0) -> None:
        self._pause_done.wait(timeout=timeout)

    def stop(self) -> None:
        with self._cond:
            self._stopping = True
            self._latest = None
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _try_reconnect_due(self) -> None:
        if self._is_connected_fn():
            return
        now = time.monotonic()
        if (now - self._last_retry_ts) >= 2.0:
            self._last_retry_ts = now
            try:
                self._connect_fn()
            except Exception:
                pass

    def _run(self) -> None:
        was_inactive = False
        with self._cond:
            initially_inactive = self._paused or (not self._enabled)
        if not initially_inactive:
            try:
                ok = self._connect_fn()
                _log.info("HID slot %s initial connect=%s", self.name, ok)
            except Exception as exc:
                _log.warning("HID slot %s connect error: %r", self.name, exc)
        else:
            was_inactive = True
            self._pause_done.set()

        while True:
            with self._cond:
                while not self._stopping:
                    inactive = self._paused or (not self._enabled)
                    if inactive:
                        if not was_inactive:
                            was_inactive = True
                            self._cond.release()
                            try:
                                self._restore_fn()
                            except Exception:
                                pass
                            finally:
                                self._pause_done.set()
                                self._cond.acquire()
                            continue
                        self._cond.wait(timeout=0.1)
                        continue

                    if was_inactive:
                        was_inactive = False
                        self._last_retry_ts = 0.0
                        self._cond.release()
                        try:
                            self._connect_fn()
                        except Exception:
                            pass
                        finally:
                            self._cond.acquire()
                        continue

                    if self._latest is not None:
                        break
                    self._cond.wait(timeout=0.2)
                    if not self._stopping and not (self._paused or (not self._enabled)) and not self._is_connected_fn():
                        break

                if self._stopping:
                    break
                frame = self._latest
                self._latest = None

            self._try_reconnect_due()
            if self._is_connected_fn() and frame is not None:
                try:
                    self._send_fn(frame)
                except Exception:
                    pass

        try:
            self._restore_fn()
        except Exception:
            pass


@dataclass(frozen=True, slots=True)
class EngineTelemetry:
    """Live thread-safe status snapshot consumed by the HUD and tests."""

    fps: float
    paused: bool
    asus_connected: bool
    ronin_connected: bool
    sustained_black: bool
    capture_backend: str
    ghelper_polling_conflict: bool
    last_preview_grid: np.ndarray | None
    last_asus_zones: np.ndarray | None
    openrgb_connected: bool = False
    openrgb_devices: tuple[str, ...] = ()
    needs_openrgb_setup: bool = False
    openrgb_installed: bool = False
    discovery_summary: str = ""
    detected_devices: tuple[DetectedDevice, ...] = ()
    conflicts: tuple[str, ...] = ()
    wireless_notice: str = ""
    openrgb_overlap_detectors: tuple[str, ...] = ()


class AmbiSyncEngine:
    """Coordinates screen capture, colour grading, and dual/universal keyboard writers."""

    def __init__(
        self,
        settings: SyncSettings,
        capturer_factory: Callable[[int], _Capturer] | None = None,
        asus_driver: Any | None = None,
        ronin_driver: Any | None = None,
        openrgb_driver: Any | None = None,
        ghelper_state: GHelperState | None = None,
        discovery_fn: Callable[[tuple[str, ...]], DiscoverySnapshot] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._settings = settings
        self._manual_settings = settings
        self._app_profile_target: str | None = None
        self._app_profile_paused = False
        self._last_app_check = 0.0
        self._ghelper = ghelper_state or read_ghelper_state()
        self._capturer_factory = capturer_factory or (lambda idx: ScreenCapturer(monitor_index=idx))
        self._asus = asus_driver if asus_driver is not None else AsusAuraDriver()
        self._ronin = ronin_driver if ronin_driver is not None else EvoFoxRoninDriver()
        self._openrgb = (
            openrgb_driver
            if openrgb_driver is not None
            else OpenRGBDriver(skip_device_fn=self._should_skip_openrgb)
        )
        self._discovery_fn = discovery_fn or (lambda names: discover_hardware(openrgb_device_names=names))
        self._pipeline = ColorPipeline()

        self._capturer: _Capturer | None = None
        self._pending_monitor: int | None = None
        self._pending_reset = False
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._capture_thread: threading.Thread | None = None
        self._discovery_thread: threading.Thread | None = None

        self._asus_slot = _DeviceSlot(
            name="asus",
            send_fn=self._asus.send_zones,
            connect_fn=self._asus.connect,
            is_connected_fn=lambda: self._asus.is_connected,
            restore_fn=lambda: self._asus.restore_and_close(self._ghelper),
            initial_enabled=settings.asus_enabled,
        )
        self._ronin_slot = _DeviceSlot(
            name="ronin",
            send_fn=self._ronin.send_grid,
            connect_fn=self._ronin.connect,
            is_connected_fn=lambda: self._ronin.is_connected,
            restore_fn=self._ronin.restore_and_close,
            initial_enabled=settings.ronin_enabled,
        )
        self._openrgb_slot = _DeviceSlot(
            name="openrgb",
            send_fn=self._openrgb.send_grid,
            connect_fn=self._openrgb.connect,
            is_connected_fn=lambda: self._openrgb.is_connected,
            restore_fn=self._openrgb.restore_and_close,
            initial_enabled=settings.openrgb_enabled,
        )

        self._fps = 0.0
        self._sustained_black = False
        self._backend_name = "stopped"
        self._preview_grid: np.ndarray | None = None
        self._preview_asus: np.ndarray | None = None
        self._auto_paused_by_lock = False
        self._discovery = DiscoverySnapshot(
            devices=(), openrgb_installed=False, openrgb_running=False, needs_openrgb_setup=False, summary=""
        )
        self._openrgb_auto_launch_attempted = False

    def _should_skip_openrgb(self, name: str) -> bool:
        low = name.lower()
        if self._asus.is_connected and ("asus" in low or "rog" in low or "aura" in low):
            return True
        if self._ronin.is_connected and ("ronin" in low or "evofox" in low or "evision" in low or "320f" in low):
            return True
        return False

    @property
    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    def start(self) -> None:
        if self._capture_thread is not None:
            return
        self._stop_event.clear()
        self._pause_event.clear()
        with self._lock:
            self._pending_monitor = self._settings.monitor_index
            self._pending_reset = True

        self._asus_slot.start()
        self._ronin_slot.start()
        self._openrgb_slot.start()
        self._discovery_thread = threading.Thread(target=self._discovery_loop, name="ambisync-discovery", daemon=True)
        self._discovery_thread.start()
        self._capture_thread = threading.Thread(target=self._capture_loop, name="ambisync-capture", daemon=True)
        self._capture_thread.start()

    def pause(self) -> None:
        if self._pause_event.is_set():
            return
        self._pause_event.set()
        self._asus_slot.set_paused(True)
        self._ronin_slot.set_paused(True)
        self._openrgb_slot.set_paused(True)
        self._asus_slot.wait_paused(timeout=2.0)
        self._ronin_slot.wait_paused(timeout=2.0)
        self._openrgb_slot.wait_paused(timeout=2.0)

    def resume(self) -> None:
        self._auto_paused_by_lock = False
        if not self._pause_event.is_set():
            return
        with self._lock:
            self._pending_reset = True
            self._sustained_black = False
        self._asus_slot.set_paused(False)
        self._ronin_slot.set_paused(False)
        self._openrgb_slot.set_paused(False)
        self._pause_event.clear()

    def on_system_lock(self) -> None:
        """Pause and release hardware cleanly when Windows locks or sleeps."""
        with self._lock:
            enabled = self._settings.pause_on_lock
        if not enabled or self.is_paused:
            return
        self._auto_paused_by_lock = True
        self.pause()

    def on_system_unlock(self) -> None:
        """Resume automatically on unlock/wake only if paused by system lock."""
        if not self._auto_paused_by_lock:
            return
        self._auto_paused_by_lock = False
        if self._app_profile_target == "pause":
            return
        self.resume()

    def update_settings(self, settings: SyncSettings) -> None:
        with self._lock:
            if self._app_profile_target is None:
                self._manual_settings = settings
            if settings.monitor_index != self._settings.monitor_index:
                self._pending_monitor = settings.monitor_index
                self._pending_reset = True
            self._settings = settings
        self._asus_slot.set_enabled(settings.asus_enabled)
        self._ronin_slot.set_enabled(settings.ronin_enabled)
        self._openrgb_slot.set_enabled(settings.openrgb_enabled)

    def _check_app_profile(self) -> None:
        now = time.monotonic()
        if now - self._last_app_check < 0.5:
            return
        self._last_app_check = now
        with self._lock:
            settings = self._settings
            manual = self._manual_settings
        target = None
        if settings.app_profiles_enabled:
            try:
                exe = get_foreground_process_name()
            except Exception:
                exe = None
            target = settings.app_profiles.get((exe or "").lower())
        if target == self._app_profile_target:
            return
        was_profile_pause = self._app_profile_paused
        self._app_profile_target = target
        self._app_profile_paused = False
        if was_profile_pause and not self._app_profile_paused:
            self.resume()
        if target == "pause":
            if not self.is_paused:
                self._app_profile_paused = True
                self.pause()
            return
        if target in PRESETS:
            base = PRESETS[target]
            applied = replace(base, monitor_index=settings.monitor_index, asus_enabled=settings.asus_enabled,
                              ronin_enabled=settings.ronin_enabled, openrgb_enabled=settings.openrgb_enabled,
                              asus_brightness=settings.asus_brightness, ronin_brightness=settings.ronin_brightness,
                              openrgb_brightness=settings.openrgb_brightness, pause_on_lock=settings.pause_on_lock,
                              app_profiles_enabled=settings.app_profiles_enabled, app_profiles=settings.app_profiles)
        else:
            applied = manual
        with self._lock:
            self._settings = applied
        self._pipeline.reset()
        self._asus_slot.set_enabled(applied.asus_enabled)
        self._ronin_slot.set_enabled(applied.ronin_enabled)
        self._openrgb_slot.set_enabled(applied.openrgb_enabled)

    def stop(self) -> None:
        self._stop_event.set()
        if self._capture_thread is not None:
            self._capture_thread.join(timeout=2.0)
            self._capture_thread = None
        if self._discovery_thread is not None:
            self._discovery_thread.join(timeout=1.0)
            self._discovery_thread = None
        self._asus_slot.stop()
        self._ronin_slot.stop()
        self._openrgb_slot.stop()
        with self._lock:
            self._backend_name = "stopped"

    def get_telemetry(self) -> EngineTelemetry:
        with self._lock:
            grid = None if self._preview_grid is None else self._preview_grid.copy()
            asus_z = None if self._preview_asus is None else self._preview_asus.copy()
            fps = self._fps
            black = self._sustained_black
            backend = self._backend_name
            disc = self._discovery
        orgb_names = tuple(getattr(self._openrgb, "device_names", ()) or ())
        return EngineTelemetry(
            fps=fps,
            paused=self.is_paused,
            asus_connected=bool(self._asus.is_connected),
            ronin_connected=bool(self._ronin.is_connected),
            sustained_black=black,
            capture_backend=backend,
            ghelper_polling_conflict=self._ghelper.is_polling_conflict,
            last_preview_grid=grid,
            last_asus_zones=asus_z,
            openrgb_connected=bool(self._openrgb.is_connected),
            openrgb_devices=orgb_names,
            needs_openrgb_setup=disc.needs_openrgb_setup,
            openrgb_installed=disc.openrgb_installed,
            discovery_summary=disc.summary,
            detected_devices=disc.devices,
            conflicts=disc.conflicts,
            wireless_notice=disc.wireless_notice,
            openrgb_overlap_detectors=disc.openrgb_overlap_detectors,
        )

    def read_ronin_hardware(self) -> RoninHardwareProfile | None:
        """Safely pause Ronin stream if needed to read onboard hardware settings."""
        was_paused = self.is_paused
        if not was_paused and self._settings.ronin_enabled:
            self._ronin_slot.set_paused(True)
            self._ronin_slot.wait_paused(timeout=2.0)
        try:
            fn = getattr(self._ronin, "read_hardware_profile", None)
            return fn() if fn is not None else None
        finally:
            if not was_paused and self._settings.ronin_enabled:
                self._ronin_slot.set_paused(False)

    def apply_ronin_hardware(
        self,
        *,
        lock_win: bool | None = None,
        key_wasd: bool | None = None,
        hit_delay: int | None = None,
        report_rate: int | None = None,
        light_mode: int | None = None,
    ) -> bool:
        """Safely pause Ronin stream, update onboard settings (`0x01/0x06/0x02`), and resume."""
        was_paused = self.is_paused
        if not was_paused and self._settings.ronin_enabled:
            self._ronin_slot.set_paused(True)
            self._ronin_slot.wait_paused(timeout=2.0)
        try:
            fn = getattr(self._ronin, "apply_hardware_profile", None)
            if fn is None:
                return False
            return bool(
                fn(
                    lock_win=lock_win,
                    key_wasd=key_wasd,
                    hit_delay=hit_delay,
                    report_rate=report_rate,
                    light_mode=light_mode,
                )
            )
        finally:
            if not was_paused and self._settings.ronin_enabled:
                self._ronin_slot.set_paused(False)

    def refresh_discovery(self) -> DiscoverySnapshot:
        """Scan connected USB HID devices and OpenRGB server availability."""
        orgb_names = tuple(getattr(self._openrgb, "device_names", ()) or ())
        snap = self._discovery_fn(orgb_names)
        if (snap.openrgb_installed and not snap.openrgb_running and any(d.needs_driver for d in snap.devices)
                and not self._openrgb_auto_launch_attempted):
            self._openrgb_auto_launch_attempted = True
            if launch_openrgb_server(wait_s=2.0):
                snap = self._discovery_fn(orgb_names)
        with self._lock:
            self._discovery = snap
        return snap

    def _discovery_loop(self) -> None:
        # Let the native HID slots claim ASUS/Ronin devices before OpenRGB is considered.
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not self._stop_event.is_set():
            if ((not self._settings.asus_enabled or self._asus.is_connected)
                    and (not self._settings.ronin_enabled or self._ronin.is_connected)):
                break
            self._stop_event.wait(timeout=0.1)
        while not self._stop_event.is_set():
            try:
                self.refresh_discovery()
            except Exception:
                pass
            if self._stop_event.wait(timeout=5.0):
                break

    def _apply_pending_capture_ops(self) -> None:
        with self._lock:
            mon = self._pending_monitor
            self._pending_monitor = None
            reset = self._pending_reset
            self._pending_reset = False

        if mon is not None:
            if self._capturer is not None:
                try:
                    self._capturer.close()
                except Exception:
                    pass
            self._capturer = self._capturer_factory(mon)
        if reset:
            self._pipeline.reset()

    @staticmethod
    def _scale_trim(arr: np.ndarray, trim: float) -> np.ndarray:
        t = max(0.0, min(1.0, float(trim)))
        if t >= 0.999:
            return arr
        return np.clip(np.rint(arr.astype(np.float32) * t), 0, 255).astype(np.uint8)

    def _capture_loop(self) -> None:
        ema_fps = 0.0
        last_tick = time.perf_counter()
        com_inited = False
        try:
            import comtypes
            comtypes.CoInitialize()
            com_inited = True
        except Exception:
            pass
        logged_first_frame = False
        none_streak = 0
        try:
            while not self._stop_event.is_set():
                loop_start = time.perf_counter()
                self._check_app_profile()
                self._apply_pending_capture_ops()
                with self._lock:
                    settings = self._settings
                interval = 1.0 / max(5, min(90, settings.target_fps))

                if self._pause_event.is_set():
                    time.sleep(0.05)
                    last_tick = time.perf_counter()
                    none_streak = 0
                    continue

                frame = None
                if self._capturer is not None:
                    try:
                        frame = self._capturer.grab()
                    except Exception:
                        try:
                            self._capturer.reinit()
                        except Exception:
                            pass

                backend = getattr(self._capturer, "backend_name", "DXGI") if self._capturer else "init"
                if frame is not None:
                    none_streak = 0
                    if not logged_first_frame:
                        logged_first_frame = True
                        _log.info("First frame captured via %s: shape=%s mean=%.1f", backend, frame.shape, float(frame.mean()))
                    res = self._pipeline.process(frame, settings)
                    asus_out = self._scale_trim(res.asus_zones, settings.asus_brightness)
                    ronin_out = self._scale_trim(res.ronin_grid, settings.ronin_brightness)
                    orgb_out = self._scale_trim(res.ronin_grid, settings.openrgb_brightness)
                    self._asus_slot.publish(asus_out)
                    self._ronin_slot.publish(ronin_out)
                    self._openrgb_slot.publish(orgb_out)

                    now = time.perf_counter()
                    dt = max(1e-4, now - last_tick)
                    last_tick = now
                    inst = 1.0 / dt
                    ema_fps = inst if ema_fps == 0.0 else (0.85 * ema_fps + 0.15 * inst)
                    with self._lock:
                        self._backend_name = backend
                        self._fps = round(ema_fps, 1)
                        self._sustained_black = res.is_sustained_black
                        self._preview_grid = ronin_out
                        self._preview_asus = asus_out
                else:
                    none_streak += 1
                    with self._lock:
                        self._backend_name = backend
                    if none_streak >= 4:
                        time.sleep(min(0.25, 0.05 * min(none_streak, 5)))
                        continue

                elapsed = time.perf_counter() - loop_start
                time.sleep(max(0.002, interval - elapsed))
        finally:
            if self._capturer is not None:
                try:
                    self._capturer.close()
                except Exception:
                    pass
                self._capturer = None
            if com_inited:
                try:
                    import comtypes
                    comtypes.CoUninitialize()
                except Exception:
                    pass

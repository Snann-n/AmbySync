"""Universal OpenRGB SDK driver mapping spatial 6x14 grids to any OpenRGB keyboard/device."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from collections.abc import Callable
from typing import Any

import numpy as np
from openrgb import OpenRGBClient
from openrgb.utils import RGBColor, ZoneType

from ambisync.discovery import is_openrgb_server_reachable

_log = logging.getLogger("ambisync.openrgb")


@dataclass(slots=True)
class _BoundOpenRGBDevice:
    device: Any
    orig_mode: int | None
    led_coords: list[tuple[int, int]]  # (row_0_5, col_0_13) per LED


def map_openrgb_device_coords(device: Any) -> list[tuple[int, int]]:
    """Compute `(row, col)` in a `6x14` grid for every LED in an OpenRGB device."""
    leds = getattr(device, "leds", ()) or ()
    total = len(leds)
    if total == 0:
        return []

    coords: list[tuple[int, int] | None] = [None] * total
    cursor = 0
    for zone in getattr(device, "zones", ()) or ():
        num = int(getattr(zone, "num_leds", 0) or len(getattr(zone, "leds", ()) or ()))
        if num <= 0:
            continue
        z_type = getattr(zone, "type", ZoneType.SINGLE)
        matrix_map = getattr(zone, "matrix_map", None)

        if z_type == ZoneType.MATRIX and matrix_map:
            h = max(1, len(matrix_map))
            w = max(1, max((len(row) for row in matrix_map), default=1))
            for y, row in enumerate(matrix_map):
                ry = min(5, max(0, round((y / max(1, h - 1)) * 5))) if h > 1 else 3
                for x, led_idx in enumerate(row):
                    if led_idx is None or led_idx < 0 or led_idx >= total:
                        continue
                    rx = min(13, max(0, round((x / max(1, w - 1)) * 13))) if w > 1 else 6
                    coords[led_idx] = (ry, rx)

        for local_i in range(num):
            idx = cursor + local_i
            if idx >= total:
                break
            if coords[idx] is None:
                if num > 1:
                    rx = min(13, max(0, round((local_i / max(1, num - 1)) * 13)))
                    coords[idx] = (3, rx)
                else:
                    coords[idx] = (3, 6)
        cursor += num

    return [c if c is not None else (3, min(13, round((i / max(1, total - 1)) * 13))) for i, c in enumerate(coords)]


def _default_openrgb_client() -> OpenRGBClient | None:
    if not is_openrgb_server_reachable():
        return None
    try:
        return OpenRGBClient(address="127.0.0.1", port=6742, name="AmbiSync")
    except Exception as exc:
        _log.debug("OpenRGB connect failed: %r", exc)
        return None


class OpenRGBDriver:
    """Streams `6x14` ambient colour grids to any OpenRGB-supported keyboard or peripheral."""

    def __init__(
        self,
        client_factory: Callable[[], Any | None] | None = None,
        skip_device_fn: Callable[[str], bool] | None = None,
        min_interval_s: float = 0.045,
        keepalive_interval_s: float = 0.5,
        delta_threshold: int = 6,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._client_factory = client_factory or _default_openrgb_client
        self._skip_device_fn = skip_device_fn
        self._clock = clock or time.monotonic
        self._client: Any | None = None
        self._bound: list[_BoundOpenRGBDevice] = []
        self._last_grid: np.ndarray | None = None
        self._last_write_ts: float = 0.0
        self._min_interval_s = min_interval_s
        self._keepalive_interval_s = keepalive_interval_s
        self._delta_threshold = delta_threshold

    @property
    def is_connected(self) -> bool:
        return self._client is not None and len(self._bound) > 0

    @property
    def device_names(self) -> tuple[str, ...]:
        return tuple(str(getattr(b.device, "name", "OpenRGB Device")) for b in self._bound)

    def connect(self) -> bool:
        """Connect to OpenRGB SDK server, claim non-native RGB devices, and enter Direct mode."""
        if self._client is None:
            self._client = self._client_factory()
        if self._client is None:
            return False

        self._bound.clear()
        self._last_grid = None
        self._last_write_ts = 0.0
        try:
            devices = list(getattr(self._client, "devices", ()) or ())
            for dev in devices:
                name = str(getattr(dev, "name", "OpenRGB Device"))
                if self._skip_device_fn is not None and self._skip_device_fn(name):
                    continue
                coords = map_openrgb_device_coords(dev)
                if not coords:
                    continue
                orig_mode = getattr(dev, "active_mode", None)
                modes = list(getattr(dev, "modes", ()) or ())
                direct_mode = next((m for m in modes if str(getattr(m, "name", "")).lower() == "direct"), None)
                if direct_mode is not None:
                    try:
                        dev.set_mode(direct_mode)
                    except Exception:
                        pass
                self._bound.append(_BoundOpenRGBDevice(device=dev, orig_mode=orig_mode, led_coords=coords))
        except Exception as exc:
            _log.warning("OpenRGB device setup error: %r", exc)
            self._close_only()
            return False

        if not self._bound:
            self._close_only()
            return False
        return True

    def send_grid(self, grid_6x14: np.ndarray) -> bool:
        """Push spatial colour grid to all bound OpenRGB devices with keepalive resend."""
        if not self.is_connected:
            return False
        now = self._clock()
        if self._last_grid is not None and (now - self._last_write_ts) < self._min_interval_s:
            return True
        if self._last_grid is not None:
            delta = int(np.abs(grid_6x14.astype(np.int16) - self._last_grid.astype(np.int16)).max())
            if delta < self._delta_threshold and (now - self._last_write_ts) < self._keepalive_interval_s:
                return True

        try:
            for item in self._bound:
                colors = [
                    RGBColor(
                        int(grid_6x14[r, c, 0]),
                        int(grid_6x14[r, c, 1]),
                        int(grid_6x14[r, c, 2]),
                    )
                    for r, c in item.led_coords
                ]
                item.device.set_colors(colors, fast=True)
            self._last_grid = grid_6x14.copy()
            self._last_write_ts = now
            return True
        except Exception as exc:
            _log.warning("OpenRGB stream error: %r", exc)
            self._close_only()
            return False

    def restore_and_close(self) -> None:
        """Restore original OpenRGB device modes and disconnect cleanly."""
        if self._client is None:
            return
        try:
            for item in self._bound:
                if item.orig_mode is not None:
                    try:
                        item.device.set_mode(item.orig_mode)
                    except Exception:
                        pass
        finally:
            self._close_only()

    def _close_only(self) -> None:
        self._bound.clear()
        self._last_grid = None
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception:
                pass
            finally:
                self._client = None

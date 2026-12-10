"""EvoFox Ronin (320F:5055, VS11K09A) per-key RGB HID driver and keymap mapper."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from ambisync.discovery import is_evision_v2_interface
from ambisync.hid_win32 import open_matching_hid

RONIN_VID = 0x320F
RONIN_PID = 0x5055
RONIN_USAGE_PAGE = 0xFF1C
RONIN_USAGE = 0x0092
RONIN_REPORT_ID = 0x04

RONIN_CMD_START_COMM = 0x01
RONIN_CMD_STOP_COMM = 0x02
RONIN_CMD_GET_FUNC = 0x05
RONIN_CMD_SET_FUNC = 0x06
RONIN_CMD_GET_KEYMAP = 0x07
RONIN_CMD_GET_COLORS = 0x0A
RONIN_CMD_SET_COLORS = 0x0B
RONIN_CMD_SEND_DYNAMIC_COLORS = 0x12
RONIN_CMD_END_DYNAMIC_COLORS = 0x13
RONIN_CMD_GET_MATRIX = 0x1B

RONIN_MODE_CUSTOM = 19
RONIN_RGB_MAX = 247
RONIN_CHUNK_SIZE = 56
RONIN_COLOR_BYTES = 384  # 128 slots * 3 bytes RGB

# Normalized (x, y) coordinates from 320f_5055_2 layout scaled to TKL width (max_x = 0.805 -> ~0.97).
_RAW_USAGE_COORDS: dict[int, tuple[float, float]] = {
    41: (0.026, 0.077), 58: (0.089, 0.077), 59: (0.141, 0.077), 60: (0.192, 0.077),
    61: (0.243, 0.077), 62: (0.307, 0.077), 63: (0.358, 0.077), 64: (0.409, 0.077),
    65: (0.460, 0.077), 66: (0.524, 0.077), 67: (0.575, 0.077), 68: (0.626, 0.077),
    69: (0.677, 0.077), 76: (0.741, 0.077),
    53: (0.026, 0.269), 30: (0.077, 0.269), 31: (0.128, 0.269), 32: (0.179, 0.269),
    33: (0.230, 0.269), 34: (0.281, 0.269), 35: (0.332, 0.269), 36: (0.383, 0.269),
    37: (0.435, 0.269), 38: (0.486, 0.269), 39: (0.537, 0.269), 45: (0.588, 0.269),
    46: (0.639, 0.269), 42: (0.716, 0.269),
    43: (0.038, 0.423), 20: (0.102, 0.423), 26: (0.153, 0.423), 8: (0.204, 0.423),
    21: (0.256, 0.423), 23: (0.307, 0.423), 28: (0.358, 0.423), 24: (0.409, 0.423),
    12: (0.460, 0.423), 18: (0.511, 0.423), 19: (0.562, 0.423), 47: (0.613, 0.423),
    48: (0.665, 0.423), 49: (0.729, 0.423),
    57: (0.045, 0.577), 4: (0.115, 0.577), 22: (0.166, 0.577), 7: (0.217, 0.577),
    9: (0.268, 0.577), 10: (0.320, 0.577), 11: (0.371, 0.577), 13: (0.422, 0.577),
    14: (0.473, 0.577), 15: (0.524, 0.577), 51: (0.575, 0.577), 52: (0.626, 0.577),
    40: (0.709, 0.577), 75: (0.805, 0.577),
    225: (0.058, 0.731), 29: (0.141, 0.731), 27: (0.192, 0.731), 6: (0.243, 0.731),
    25: (0.294, 0.731), 5: (0.345, 0.731), 17: (0.396, 0.731), 16: (0.447, 0.731),
    54: (0.498, 0.731), 55: (0.550, 0.731), 56: (0.601, 0.731), 229: (0.671, 0.731),
    82: (0.756, 0.731), 78: (0.805, 0.731),
    224: (0.032, 0.885), 227: (0.096, 0.885), 226: (0.160, 0.885), 44: (0.351, 0.885),
    230: (0.543, 0.885), 174: (0.607, 0.885), 80: (0.703, 0.885), 81: (0.754, 0.885),
    79: (0.805, 0.885),
    # Common ISO / 75% extra usages
    50: (0.700, 0.577), 100: (0.080, 0.731), 228: (0.640, 0.885), 231: (0.610, 0.885),
    73: (0.760, 0.269), 74: (0.780, 0.269), 77: (0.780, 0.423),
}

_MOD_BIT_TO_USAGE = (
    (0x01, 224), (0x02, 225), (0x04, 226), (0x08, 227),
    (0x10, 228), (0x20, 229), (0x40, 230), (0x80, 231),
)


@dataclass(frozen=True, slots=True)
class RoninHardwareProfile:
    """On-board EVision V2 hardware function settings (`0x05` / `0x06`)."""

    light_mode: int
    brightness: int
    key_wasd: bool
    six_key_no_conflict: bool
    lock_win: bool
    report_rate: int
    hit_delay: int
    raw_block: bytes


class _RoninTransport(Protocol):
    def write_report(self, data: bytes, timeout_ms: int = 500) -> bool: ...
    def read_report(self, size: int = 64, timeout_ms: int = 500) -> bytes | None: ...
    def close(self) -> None: ...


def build_evision_packet(cmd: int, offset: int = 0, data: bytes = b"", length: int = 0) -> bytes:
    """Build a 64-byte EVision HID packet with LE 16-bit checksum at bytes 1..2."""
    out = bytearray(64)
    out[0] = RONIN_REPORT_ID
    out[3] = cmd & 0xFF
    out[4] = (len(data) if data else length) & 0xFF
    out[5] = offset & 0xFF
    out[6] = (offset >> 8) & 0xFF
    if data:
        n = min(56, len(data))
        out[8 : 8 + n] = data[:n]
    chk = sum(out[3:64]) & 0xFFFF
    out[1] = chk & 0xFF
    out[2] = (chk >> 8) & 0xFF
    return bytes(out)


def _decode_hid_usage(key_type: int, code1: int, code2: int) -> int | None:
    if key_type in (18, 32):
        if code2:
            return code2
        for mask, usage in _MOD_BIT_TO_USAGE:
            if code1 & mask:
                return usage
    return None


def build_ronin_slot_coords(keymap_bytes: bytes, light_matrix: bytes) -> list[tuple[int, float, float]]:
    """Map each active Ronin colour-table index to normalized (x, y) keycap coordinates."""
    coords_by_cidx: dict[int, tuple[float, float]] = {}
    for slot in range(min(128, len(light_matrix))):
        cidx = light_matrix[slot]
        if cidx >= 128 or cidx in coords_by_cidx:
            continue

        usage = None
        if len(keymap_bytes) >= (slot + 1) * 3:
            usage = _decode_hid_usage(
                keymap_bytes[3 * slot],
                keymap_bytes[3 * slot + 1],
                keymap_bytes[3 * slot + 2],
            )
        if usage is not None and usage in _RAW_USAGE_COORDS:
            rx, ry = _RAW_USAGE_COORDS[usage]
            x = min(1.0, max(0.0, (rx - 0.026) / (0.805 - 0.026)))
            y = min(1.0, max(0.0, (ry - 0.077) / (0.885 - 0.077)))
        else:
            col = slot // 8
            row = min(5, slot % 8)
            x = min(1.0, max(0.0, col / 14.0))
            y = min(1.0, max(0.0, row / 5.0))
        coords_by_cidx[cidx] = (x, y)

    return [(cidx, xy[0], xy[1]) for cidx, xy in sorted(coords_by_cidx.items())]


def sample_grid_to_ronin_bytes(
    grid_6x14: np.ndarray,
    slot_coords: list[tuple[int, float, float]],
) -> bytes:
    """Project a `(6, 14, 3)` spatial frame onto 128 Ronin colour slots clamped to `0..247`."""
    buf = bytearray(RONIN_COLOR_BYTES)
    clamped = np.clip(grid_6x14, 0, RONIN_RGB_MAX)
    for cidx, x, y in slot_coords:
        if not (0 <= cidx < 128):
            continue
        col = min(13, max(0, round(x * 13)))
        row = min(5, max(0, round(y * 5)))
        r, g, b = clamped[row, col]
        off = cidx * 3
        buf[off] = int(r)
        buf[off + 1] = int(g)
        buf[off + 2] = int(b)
    return bytes(buf)


class EvoFoxRoninDriver:
    """Manages EvoFox Ronin (`320F:5055`) volatile direct RGB streaming (`0x12`/`0x13`)."""

    def __init__(
        self,
        opener: Callable[[], _RoninTransport | None] | None = None,
        min_interval_s: float = 0.045,
        keepalive_interval_s: float = 0.12,
        delta_threshold: int = 6,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._opener = opener or (
            lambda: open_matching_hid(is_evision_v2_interface, vid=RONIN_VID)
        )
        self._clock = clock or time.monotonic
        self._transport: _RoninTransport | None = None
        self._slot_coords: list[tuple[int, float, float]] = []
        self._keepalive_offset: int | None = None
        self._last_sent: np.ndarray | None = None
        self._last_write_ts: float = 0.0
        self._min_interval_s = min_interval_s
        self._keepalive_interval_s = keepalive_interval_s
        self._delta_threshold = delta_threshold

    @property
    def is_connected(self) -> bool:
        return self._transport is not None

    def _query(self, cmd: int, offset: int = 0, data: bytes = b"", length: int = 0) -> bytes | None:
        if self._transport is None:
            return None
        pkt = build_evision_packet(cmd, offset=offset, data=data, length=length)
        if not self._transport.write_report(pkt, timeout_ms=500):
            return None
        for _ in range(8):
            resp = self._transport.read_report(64, timeout_ms=400)
            if resp is None:
                return None
            if len(resp) >= 8 and resp[0] == RONIN_REPORT_ID and resp[3] == (cmd & 0xFF):
                if resp[7] != 0:
                    return None
                return resp
        return None

    def _read_chunked(self, cmd: int, total_bytes: int) -> bytes | None:
        out = bytearray()
        for off in range(0, total_bytes, RONIN_CHUNK_SIZE):
            ln = min(RONIN_CHUNK_SIZE, total_bytes - off)
            resp = self._query(cmd, offset=off, length=ln)
            if resp is None:
                return None
            out.extend(resp[8 : 8 + ln])
        return bytes(out)

    def _write_dynamic_colors(self, buf: bytes) -> bool:
        for off in range(0, RONIN_COLOR_BYTES, RONIN_CHUNK_SIZE):
            chunk = buf[off : off + RONIN_CHUNK_SIZE]
            if self._query(RONIN_CMD_SEND_DYNAMIC_COLORS, offset=off, data=chunk) is None:
                return False
        return True

    def _send_keepalive(self) -> bool:
        if self._keepalive_offset is not None:
            return self._query(RONIN_CMD_SEND_DYNAMIC_COLORS, offset=self._keepalive_offset, data=b"\x00") is not None
        head = bytes(self._last_sent[:3]) if self._last_sent is not None else b"\x00\x00\x00"
        return self._query(RONIN_CMD_SEND_DYNAMIC_COLORS, offset=0, data=head) is not None

    def connect(self) -> bool:
        """Open Ronin HID endpoint and read layout without modifying onboard flash profile."""
        if self._transport is None:
            self._transport = self._opener()
        if self._transport is None:
            return False

        if not self._slot_coords:
            matrix = self._read_chunked(RONIN_CMD_GET_MATRIX, 128)
            keymap = self._read_chunked(RONIN_CMD_GET_KEYMAP, 384)
            if matrix is None or keymap is None:
                self._close_only()
                return False
            self._slot_coords = build_ronin_slot_coords(keymap, matrix)
            used_cidxs = {cidx for cidx, _, _ in self._slot_coords}
            unused = next((cidx for cidx in range(128) if cidx not in used_cidxs), None)
            self._keepalive_offset = None if unused is None else unused * 3

        self._last_sent = None
        self._last_write_ts = 0.0
        return True

    def send_grid(self, grid_6x14: np.ndarray) -> bool:
        """Stream `(6, 14, 3)` spatial frame over volatile `0x12` Direct mode with keepalive."""
        if self._transport is None:
            return False

        now = self._clock()
        if self._last_sent is not None and (now - self._last_write_ts) < self._min_interval_s:
            return True

        buf = sample_grid_to_ronin_bytes(grid_6x14, self._slot_coords)
        arr = np.frombuffer(buf, dtype=np.uint8)
        if self._last_sent is not None:
            if int(np.abs(arr.astype(np.int16) - self._last_sent.astype(np.int16)).max()) < self._delta_threshold:
                if (now - self._last_write_ts) < self._keepalive_interval_s:
                    return True
                if self._send_keepalive():
                    self._last_write_ts = now
                    return True
                self._close_only()
                return False

        if self._write_dynamic_colors(buf):
            self._last_sent = arr.copy()
            self._last_write_ts = now
            return True

        self._close_only()
        return False

    def restore_and_close(self) -> None:
        """Exit volatile `0x12` Direct mode via `0x13` so onboard lighting resumes, then close."""
        if self._transport is None:
            return
        try:
            self._query(RONIN_CMD_END_DYNAMIC_COLORS)
        finally:
            self._close_only()

    def read_hardware_profile(self) -> RoninHardwareProfile | None:
        """Read onboard profile 0 settings (`0x05`) for Win-lock, WASD swap, polling, and debounce."""
        temp_opened = False
        tr = self._transport
        if tr is None:
            tr = self._opener()
            if tr is None:
                return None
            self._transport = tr
            temp_opened = True
        try:
            resp = self._query(RONIN_CMD_GET_FUNC, offset=0, length=56)
            if not resp:
                return None
            p = bytes(resp[8:64])
            return RoninHardwareProfile(
                light_mode=p[1],
                brightness=p[2],
                key_wasd=p[19] != 0,
                six_key_no_conflict=p[20] != 0,
                lock_win=p[21] != 0,
                report_rate=p[22],
                hit_delay=p[24],
                raw_block=p,
            )
        finally:
            if temp_opened:
                self._close_only()

    def apply_hardware_profile(
        self,
        *,
        lock_win: bool | None = None,
        key_wasd: bool | None = None,
        hit_delay: int | None = None,
        report_rate: int | None = None,
        light_mode: int | None = None,
    ) -> bool:
        """Explicitly update EVision onboard hardware switches/debounce (`0x01 -> 0x06 -> 0x02`)."""
        temp_opened = False
        if self._transport is None:
            tr = self._opener()
            if tr is None:
                return False
            self._transport = tr
            temp_opened = True
        try:
            resp = self._query(RONIN_CMD_GET_FUNC, offset=0, length=56)
            if not resp:
                return False
            blk = bytearray(resp[8:64])
            if lock_win is not None:
                blk[21] = 1 if lock_win else 0
            if key_wasd is not None:
                blk[19] = 1 if key_wasd else 0
            if hit_delay is not None:
                blk[24] = max(0, min(4, int(hit_delay)))
            if report_rate is not None:
                blk[22] = max(0, min(3, int(report_rate)))
            if light_mode is not None:
                blk[1] = max(1, min(30, int(light_mode)))
                blk[2] = max(1, min(4, blk[2] or 4))

            if (
                self._query(RONIN_CMD_START_COMM) is None
                or self._query(RONIN_CMD_SET_FUNC, offset=0, data=bytes(blk)) is None
                or self._query(RONIN_CMD_STOP_COMM) is None
            ):
                return False
            return True
        finally:
            if temp_opened:
                self._close_only()

    def _close_only(self) -> None:
        self._last_sent = None
        self._last_write_ts = 0.0
        if self._transport is not None:
            try:
                self._transport.close()
            finally:
                self._transport = None

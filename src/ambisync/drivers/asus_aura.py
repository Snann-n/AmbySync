"""ASUS ROG Strix G614JU (0B05:19B6) Direct Mode and G-Helper restore HID driver."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Protocol

import numpy as np

from ambisync.config import GHelperState
from ambisync.discovery import is_asus_aura_interface
from ambisync.hid_win32 import open_matching_hid

ASUS_VID = 0x0B05
ASUS_PID = 0x19B6
ASUS_USAGE_PAGE = 0xFF31
ASUS_USAGE = 0x0079
ASUS_AURA_ID = 0x5D

# G-Helper packet4Zone order: [Z1, Z2, Z3, Z4, NA, NA, LB_R1, LB_R2, LB_R3, LB_L3, LB_L2, LB_L1]
ASUS_PACKET_4ZONE = (0, 1, 2, 3, 0, 0, 7, 7, 6, 5, 4, 4)


def build_asus_single_zone_packet(zones_8: np.ndarray | Sequence[Sequence[int]]) -> bytes:
    """Serialize average keyboard RGB into single-zone 0x5D 0xBC packet for Zephyrus/1-zone models."""
    r = int(round(sum(int(zones_8[i][0]) for i in range(4)) / 4)) & 0xFF
    g = int(round(sum(int(zones_8[i][1]) for i in range(4)) / 4)) & 0xFF
    b = int(round(sum(int(zones_8[i][2]) for i in range(4)) / 4)) & 0xFF
    return _pad64((ASUS_AURA_ID, 0xBC, 0x01, 0x01, r, g, b))


class _FeatureWriteTransport(Protocol):
    def set_feature(self, data: bytes) -> bool: ...
    def write_report(self, data: bytes, timeout_ms: int = 500) -> bool: ...
    def close(self) -> None: ...


def _pad64(payload: Sequence[int] | bytes) -> bytes:
    buf = bytearray(64)
    buf[: min(64, len(payload))] = payload[:64]
    return bytes(buf)


def build_asus_direct_packet(zones_8: np.ndarray | Sequence[Sequence[int]]) -> bytes:
    """Serialize 8 RGB zones (4 keyboard L->R + 4 lightbar) into a 64-byte 0x5D 0xBC packet."""
    pkt = bytearray(64)
    pkt[0:9] = bytes((ASUS_AURA_ID, 0xBC, 0x00, 0x01, 0x04, 0x00, 0x00, 0x00, 0x00))
    for i, zone_idx in enumerate(ASUS_PACKET_4ZONE):
        r, g, b = zones_8[zone_idx]
        off = 9 + i * 3
        pkt[off] = int(r) & 0xFF
        pkt[off + 1] = int(g) & 0xFF
        pkt[off + 2] = int(b) & 0xFF
    return bytes(pkt)


def build_asus_restore_packets(state: GHelperState) -> list[bytes]:
    """Build 0x5D 0xB3 / 0xB5 / 0xB4 firmware restore sequence from G-Helper state."""
    mode = state.aura_mode if 0 <= state.aura_mode <= 12 else 0
    speed_byte = {0: 0xE1, 1: 0xEB, 2: 0xF5}.get(state.speed, 0xEB)
    r1, g1, b1 = state.color1
    r2, g2, b2 = state.color2
    rand_flag = 0xFF if (r1 == 0 and g1 == 0 and b1 == 0) else (0x01 if mode == 1 else 0x00)

    b3 = bytearray(64)
    b3[0:13] = bytes((
        ASUS_AURA_ID,
        0xB3,
        0x00,
        mode & 0xFF,
        r1 & 0xFF,
        g1 & 0xFF,
        b1 & 0xFF,
        speed_byte,
        0x00,
        rand_flag,
        r2 & 0xFF,
        g2 & 0xFF,
        b2 & 0xFF,
    ))
    b5 = _pad64((ASUS_AURA_ID, 0xB5, 0x00, 0x00, 0x00))
    b4 = _pad64((ASUS_AURA_ID, 0xB4))
    return [bytes(b3), b5, b4]


class AsusAuraDriver:
    """Manages ASUS ROG/TUF/Zephyrus Direct Mode streaming across supported Aura PIDs."""

    def __init__(
        self,
        opener: Callable[[], _FeatureWriteTransport | None] | None = None,
    ) -> None:
        self._opener = opener or (
            lambda: open_matching_hid(is_asus_aura_interface, vid=ASUS_VID)
        )
        self._transport: _FeatureWriteTransport | None = None
        self._in_direct = False
        self._single_zone = False

    def _probe_single_zone(self) -> bool:
        """Query ASUS Aura capabilities (`5D 05 20 31 00 20`) to detect 1-zone vs 4-zone/per-key."""
        get_feat = getattr(self._transport, "get_feature", None)
        if get_feat is None:
            return False
        try:
            self._transport.write_report(_pad64((ASUS_AURA_ID, 0xB9)))
            self._transport.write_report(_pad64(bytes((ASUS_AURA_ID,)) + b"ASUS Tech.Inc."))
            self._transport.write_report(_pad64((ASUS_AURA_ID, 0x05, 0x20, 0x31, 0x00, 0x20)))
            resp = get_feat(ASUS_AURA_ID, 64)
            if resp and len(resp) >= 10 and resp[:4] == bytes((ASUS_AURA_ID, 0x05, 0x20, 0x31)):
                return resp[9] in (0x00, 0x04)
        except Exception:
            pass
        return False

    @property
    def is_connected(self) -> bool:
        return self._transport is not None

    def connect(self) -> bool:
        """Open HID interface, detect 1-zone vs 4-zone layout, and enter 0x5D Direct Mode."""
        if self._transport is None:
            self._transport = self._opener()
        if self._transport is None:
            return False
        self._single_zone = self._probe_single_zone()
        return self.enter_direct()

    def enter_direct(self) -> bool:
        """Enable awake keyboard + lightbar power and enter 0x5D Direct Mode (`0x5D 0xBC 0x01`)."""
        if self._transport is None:
            return False
        self._transport.write_report(_pad64((ASUS_AURA_ID, 0xBD, 0x01, 0xFF, 0x1F, 0xFF, 0xFF, 0xFF)))
        ok = self._transport.set_feature(_pad64((ASUS_AURA_ID, 0xBC, 0x01)))
        if ok:
            time.sleep(0.05)
            self._in_direct = True
            return True
        self._close_only()
        return False

    def send_zones(self, zones_8: np.ndarray | Sequence[Sequence[int]]) -> bool:
        """Send an 8-zone (or 1-zone fallback) colour frame; returns False on disconnect."""
        if self._transport is None:
            return False
        if not self._in_direct and not self.enter_direct():
            return False
        pkt = build_asus_single_zone_packet(zones_8) if self._single_zone else build_asus_direct_packet(zones_8)
        if self._transport.set_feature(pkt):
            return True
        self._close_only()
        return False

    def restore_and_close(self, state: GHelperState | None = None) -> None:
        """Exit Direct Mode, restore Aura firmware mode from G-Helper config, and close handle."""
        if self._transport is None:
            return
        try:
            self._transport.set_feature(_pad64((ASUS_AURA_ID, 0xBC, 0x00)))
            if state is not None:
                for pkt in build_asus_restore_packets(state):
                    self._transport.write_report(pkt)
        finally:
            self._close_only()

    def _close_only(self) -> None:
        self._in_direct = False
        if self._transport is not None:
            try:
                self._transport.close()
            finally:
                self._transport = None

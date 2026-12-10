import numpy as np

from ambisync.config import GHelperState
from ambisync.drivers.asus_aura import (
    ASUS_PACKET_4ZONE,
    AsusAuraDriver,
    build_asus_direct_packet,
    build_asus_restore_packets,
    build_asus_single_zone_packet,
)


def test_build_asus_direct_packet_layout():
    zones = np.array(
        [
            [10, 20, 30],   # 0: KB Z1
            [40, 50, 60],   # 1: KB Z2
            [70, 80, 90],   # 2: KB Z3
            [100, 110, 120],# 3: KB Z4
            [130, 140, 150],# 4: LB L1
            [160, 170, 180],# 5: LB L2
            [190, 200, 210],# 6: LB L3
            [220, 230, 240],# 7: LB R
        ],
        dtype=np.uint8,
    )
    pkt = build_asus_direct_packet(zones)
    assert len(pkt) == 64
    assert pkt[:9] == bytes([0x5D, 0xBC, 0x00, 0x01, 0x04, 0x00, 0x00, 0x00, 0x00])
    for i, zone_idx in enumerate(ASUS_PACKET_4ZONE):
        assert list(pkt[9 + i * 3 : 12 + i * 3]) == list(zones[zone_idx])


def test_build_asus_restore_packets_hardware_and_software_fallback():
    hw_state = GHelperState(aura_mode=1, color1=(255, 10, 20), color2=(0, 30, 40), speed=2)
    pkts_hw = build_asus_restore_packets(hw_state)
    assert len(pkts_hw) == 3
    assert pkts_hw[0][:13] == bytes([0x5D, 0xB3, 0x00, 1, 255, 10, 20, 0xF5, 0x00, 0x01, 0, 30, 40])
    assert pkts_hw[1][:5] == bytes([0x5D, 0xB5, 0x00, 0x00, 0x00])
    assert pkts_hw[2][:2] == bytes([0x5D, 0xB4])

    sw_state = GHelperState(aura_mode=24, color1=(12, 34, 56), color2=(0, 0, 0), speed=1)
    pkts_sw = build_asus_restore_packets(sw_state)
    # Software mode (>= 20) falls back to firmware Static (0) with configured color1
    assert pkts_sw[0][:7] == bytes([0x5D, 0xB3, 0x00, 0x00, 12, 34, 56])


class _FakeTransport:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.features: list[bytes] = []
        self.writes: list[bytes] = []
        self.closed = False

    def set_feature(self, data: bytes) -> bool:
        if self.fail:
            return False
        self.features.append(bytes(data))
        return True

    def write_report(self, data: bytes) -> bool:
        if self.fail:
            return False
        self.writes.append(bytes(data))
        return True

    def close(self) -> None:
        self.closed = True


def test_asus_driver_lifecycle_and_missing_device():
    missing = AsusAuraDriver(opener=lambda: None)
    assert missing.connect() is False
    assert missing.send_zones(np.zeros((8, 3), dtype=np.uint8)) is False
    missing.restore_and_close(GHelperState())  # must not raise

    fake = _FakeTransport()
    drv = AsusAuraDriver(opener=lambda: fake)
    assert drv.connect() is True
    assert fake.writes[0][:3] == bytes([0x5D, 0xBD, 0x01])
    assert fake.features[0][:3] == bytes([0x5D, 0xBC, 0x01])
    assert drv.send_zones(np.full((8, 3), 120, dtype=np.uint8)) is True
    assert len(fake.features) == 2

    drv.restore_and_close(GHelperState(aura_mode=24, color1=(100, 150, 200)))
    assert fake.features[-1][:3] == bytes([0x5D, 0xBC, 0x00])
    assert len(fake.writes) == 4
    assert fake.closed is True


def test_asus_single_zone_probe_and_packet():
    class _SingleZoneTransport(_FakeTransport):
        def get_feature(self, report_id: int, length: int = 64) -> bytes | None:
            resp = bytearray(length)
            resp[:4] = bytes((report_id, 0x05, 0x20, 0x31))
            resp[9] = 0x04  # SingleZone
            return bytes(resp)

    t = _SingleZoneTransport()
    drv = AsusAuraDriver(opener=lambda: t)
    assert drv.connect() is True
    zones = np.array([[100, 0, 0], [100, 0, 0], [100, 0, 0], [100, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]], dtype=np.uint8)
    assert drv.send_zones(zones) is True
    assert t.features[-1][:7] == bytes([0x5D, 0xBC, 0x01, 0x01, 100, 0, 0])
    assert build_asus_single_zone_packet(zones)[:7] == bytes([0x5D, 0xBC, 0x01, 0x01, 100, 0, 0])

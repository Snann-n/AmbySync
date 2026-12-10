import numpy as np

from ambisync.drivers.evofox_ronin import (
    RONIN_CMD_END_DYNAMIC_COLORS,
    RONIN_CMD_GET_COLORS,
    RONIN_CMD_GET_FUNC,
    RONIN_CMD_GET_KEYMAP,
    RONIN_CMD_GET_MATRIX,
    RONIN_CMD_SEND_DYNAMIC_COLORS,
    RONIN_CMD_SET_COLORS,
    RONIN_CMD_SET_FUNC,
    RONIN_CMD_START_COMM,
    RONIN_CMD_STOP_COMM,
    RONIN_MODE_CUSTOM,
    RONIN_REPORT_ID,
    RONIN_RGB_MAX,
    EvoFoxRoninDriver,
    build_evision_packet,
    build_ronin_slot_coords,
    sample_grid_to_ronin_bytes,
)


def test_build_evision_packet_checksum_and_header():
    payload = bytes([10, 20, 30, 40])
    pkt = build_evision_packet(cmd=RONIN_CMD_SET_COLORS, offset=0x0150, data=payload)
    assert len(pkt) == 64
    assert pkt[0] == RONIN_REPORT_ID
    expected_chk = sum(pkt[3:64]) & 0xFFFF
    assert pkt[1] == (expected_chk & 0xFF)
    assert pkt[2] == ((expected_chk >> 8) & 0xFF)
    assert pkt[3] == RONIN_CMD_SET_COLORS
    assert pkt[4] == len(payload)
    assert pkt[5] == 0x50 and pkt[6] == 0x01
    assert pkt[8:12] == payload


def test_sample_grid_to_ronin_bytes_clamps_and_maps_left_right():
    grid = np.zeros((6, 14, 3), dtype=np.uint8)
    grid[:, :7] = [255, 10, 0]   # > 247 on R -> must clamp to 247
    grid[:, 7:] = [0, 250, 255]  # > 247 on G, B -> must clamp to 247

    slot_coords = [
        (0, 0.05, 0.1),   # far left -> cidx 0
        (5, 0.95, 0.8),   # far right -> cidx 5
    ]
    buf = sample_grid_to_ronin_bytes(grid, slot_coords)
    assert len(buf) == 384
    assert tuple(buf[0:3]) == (RONIN_RGB_MAX, 10, 0)
    assert tuple(buf[15:18]) == (0, RONIN_RGB_MAX, RONIN_RGB_MAX)


def test_build_ronin_slot_coords_uses_keymap_and_skips_ff():
    keymap = bytearray(384)
    # slot 0 = Esc (type 32, mod 0, code 41)
    keymap[0:3] = bytes((32, 0, 41))
    # slot 125 = Right Arrow (type 32, mod 0, code 79)
    keymap[125 * 3 : 125 * 3 + 3] = bytes((32, 0, 79))

    matrix = bytearray([0xFF] * 128)
    matrix[0] = 0
    matrix[125] = 100
    matrix[2] = 0xFF  # unset -> skipped

    coords = build_ronin_slot_coords(bytes(keymap), bytes(matrix))
    cidxs = {cidx: (x, y) for cidx, x, y in coords}
    assert 0 in cidxs and 100 in cidxs
    assert len(coords) == 2
    assert cidxs[0][0] < 0.15
    assert cidxs[100][0] > 0.85


def test_build_ronin_slot_coords_spans_all_six_rows():
    # Esc (41, ry=0.077 -> row 0) and Space (44, ry=0.885 -> row 5)
    keymap = bytearray(384)
    keymap[0:3] = bytes((32, 0, 41))
    keymap[30:33] = bytes((32, 0, 44))
    matrix = bytearray([0xFF] * 128)
    matrix[0] = 0
    matrix[10] = 1

    coords = build_ronin_slot_coords(bytes(keymap), bytes(matrix))
    grid = np.zeros((6, 14, 3), dtype=np.uint8)
    grid[0, :] = [111, 0, 0]
    grid[5, :] = [0, 0, 222]
    buf = sample_grid_to_ronin_bytes(grid, coords)
    assert tuple(buf[0:3]) == (111, 0, 0)
    assert tuple(buf[3:6]) == (0, 0, 222)


class _FakeRoninHid:
    def __init__(self) -> None:
        self.closed = False
        self.written: list[bytes] = []
        self._pending_replies: list[bytes] = []
        self.func_block = bytearray([0, 6, 4, 0, 0xFF, 0, 255, 247, 254] + [0] * 47)
        self.user_colors = bytearray([100, 120, 140] * 128)
        self.dynamic_colors = bytearray(384)
        self.dynamic_active = False
        self.matrix = bytearray(range(128))
        self.matrix[71] = 0xFF
        self.keymap = bytearray(384)
        self.keymap[0:3] = bytes((32, 0, 41))
        self.keymap[120 * 3 : 120 * 3 + 3] = bytes((32, 0, 79))

    def _reply(self, cmd: int, length: int, offset: int, payload: bytes) -> bytes:
        resp = bytearray(64)
        resp[0] = RONIN_REPORT_ID
        resp[3] = cmd
        resp[4] = length
        resp[5] = offset & 0xFF
        resp[6] = (offset >> 8) & 0xFF
        resp[7] = 0
        resp[8 : 8 + len(payload)] = payload
        return bytes(resp)

    def write_report(self, data: bytes, timeout_ms: int = 500) -> bool:
        self.written.append(bytes(data))
        cmd = data[3]
        ln = data[4]
        off = data[5] | (data[6] << 8)
        if cmd == RONIN_CMD_GET_FUNC:
            self._pending_replies.append(self._reply(cmd, ln, off, bytes(self.func_block[:ln])))
        elif cmd == RONIN_CMD_GET_COLORS:
            self._pending_replies.append(self._reply(cmd, ln, off, bytes(self.user_colors[off : off + ln])))
        elif cmd == RONIN_CMD_GET_MATRIX:
            self._pending_replies.append(self._reply(cmd, ln, off, bytes(self.matrix[off : off + ln])))
        elif cmd == RONIN_CMD_GET_KEYMAP:
            self._pending_replies.append(self._reply(cmd, ln, off, bytes(self.keymap[off : off + ln])))
        elif cmd == RONIN_CMD_SET_COLORS:
            self.user_colors[off : off + ln] = data[8 : 8 + ln]
            self._pending_replies.append(self._reply(cmd, ln, off, data[8 : 8 + ln]))
        elif cmd == RONIN_CMD_SEND_DYNAMIC_COLORS:
            self.dynamic_active = True
            self.dynamic_colors[off : off + ln] = data[8 : 8 + ln]
            self._pending_replies.append(self._reply(cmd, ln, off, b""))
        elif cmd == RONIN_CMD_END_DYNAMIC_COLORS:
            self.dynamic_active = False
            self._pending_replies.append(self._reply(cmd, ln, off, b""))
        elif cmd == RONIN_CMD_SET_FUNC:
            self.func_block[:ln] = data[8 : 8 + ln]
            self._pending_replies.append(self._reply(cmd, ln, off, b""))
        else:
            self._pending_replies.append(self._reply(cmd, ln, off, b""))
        return True

    def read_report(self, size: int = 64, timeout_ms: int = 500) -> bytes | None:
        return self._pending_replies.pop(0) if self._pending_replies else None

    def close(self) -> None:
        self.closed = True


def test_ronin_driver_uses_volatile_dynamic_mode_without_flash_commits():
    missing = EvoFoxRoninDriver(opener=lambda: None)
    assert missing.connect() is False
    assert missing.send_grid(np.zeros((6, 14, 3), dtype=np.uint8)) is False

    fake = _FakeRoninHid()
    orig_colors_copy = bytes(fake.user_colors)
    orig_func_copy = bytes(fake.func_block)

    clock = [10.0]
    drv = EvoFoxRoninDriver(
        opener=lambda: fake,
        min_interval_s=0.0,
        keepalive_interval_s=0.12,
        delta_threshold=4,
        clock=lambda: clock[0],
    )
    assert drv.connect() is True
    # Connect must NOT overwrite onboard profile or flash mode (causes blink/flicker)
    assert fake.func_block == orig_func_copy
    assert RONIN_CMD_START_COMM not in [p[3] for p in fake.written]

    grid = np.full((6, 14, 3), 200, dtype=np.uint8)
    writes_before = len(fake.written)
    assert drv.send_grid(grid) is True
    cmds_sent = [p[3] for p in fake.written[writes_before:]]
    assert all(c == RONIN_CMD_SEND_DYNAMIC_COLORS for c in cmds_sent)
    assert RONIN_CMD_START_COMM not in cmds_sent
    assert RONIN_CMD_STOP_COMM not in cmds_sent
    assert RONIN_CMD_SET_COLORS not in cmds_sent
    assert fake.dynamic_active is True
    assert tuple(fake.dynamic_colors[0:3]) == (200, 200, 200)

    # Identical frame within keepalive window should be delta-gated (0 USB writes)
    clock[0] = 10.05
    writes_after_first = len(fake.written)
    assert drv.send_grid(grid) is True
    assert len(fake.written) == writes_after_first

    # After keepalive interval elapses on a static frame, send a 1-packet 0x12 keepalive
    clock[0] = 10.20
    assert drv.send_grid(grid) is True
    keepalive_pkts = fake.written[writes_after_first:]
    assert len(keepalive_pkts) == 1
    assert keepalive_pkts[0][3] == RONIN_CMD_SEND_DYNAMIC_COLORS
    # Unused cidx 71 -> offset 71*3=213 so live key colors aren't touched
    assert (keepalive_pkts[0][5] | (keepalive_pkts[0][6] << 8)) == 71 * 3

    drv.restore_and_close()
    assert fake.dynamic_active is False
    assert any(p[3] == RONIN_CMD_END_DYNAMIC_COLORS for p in fake.written)
    assert bytes(fake.user_colors) == orig_colors_copy
    assert bytes(fake.func_block) == orig_func_copy
    assert fake.closed is True


def test_ronin_reconnect_and_nak_rejection():
    fake = _FakeRoninHid()
    orig_colors_copy = bytes(fake.user_colors)
    orig_func_copy = bytes(fake.func_block)

    drv = EvoFoxRoninDriver(opener=lambda: fake, min_interval_s=0.0, delta_threshold=1)
    assert drv.connect() is True
    assert drv.send_grid(np.full((6, 14, 3), 180, dtype=np.uint8)) is True

    # Simulate unexpected unplug/BT switch mid-movie, then reconnect
    drv._close_only()
    assert drv.connect() is True
    drv.restore_and_close()
    assert bytes(fake.user_colors) == orig_colors_copy
    assert bytes(fake.func_block) == orig_func_copy

    # NAK (resp[7] == 0xFF) must be rejected by _query
    class _NakHid(_FakeRoninHid):
        def _reply(self, cmd: int, length: int, offset: int, payload: bytes) -> bytes:
            r = bytearray(super()._reply(cmd, length, offset, payload))
            r[7] = 0xFF
            return bytes(r)

    nak_drv = EvoFoxRoninDriver(opener=lambda: _NakHid())
    assert nak_drv.connect() is False


def test_ronin_hardware_profile_read_and_apply():
    fake = _FakeRoninHid()
    drv = EvoFoxRoninDriver(opener=lambda: fake)
    prof = drv.read_hardware_profile()
    assert prof is not None
    assert prof.light_mode == 6
    assert prof.lock_win is False
    assert prof.key_wasd is False
    assert prof.hit_delay == 0

    ok = drv.apply_hardware_profile(lock_win=True, key_wasd=True, hit_delay=2, report_rate=0, light_mode=6)
    assert ok is True
    assert fake.func_block[21] == 1  # lock_win
    assert fake.func_block[19] == 1  # key_wasd
    assert fake.func_block[24] == 2  # hit_delay anti-chatter
    assert fake.func_block[1] == 6   # static light mode
    cmds = [p[3] for p in fake.written]
    assert RONIN_CMD_START_COMM in cmds and RONIN_CMD_STOP_COMM in cmds

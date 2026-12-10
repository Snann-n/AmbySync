from dataclasses import dataclass

import numpy as np
from openrgb.utils import ZoneType

from ambisync.drivers.openrgb_driver import OpenRGBDriver, map_openrgb_device_coords


@dataclass
class _FakeMode:
    id: int
    name: str


@dataclass
class _FakeZone:
    name: str
    type: ZoneType
    num_leds: int
    matrix_map: list[list[int | None]] | None = None


class _FakeDevice:
    def __init__(self, name: str, zones: list[_FakeZone], num_leds: int) -> None:
        self.name = name
        self.zones = zones
        self.leds = [object() for _ in range(num_leds)]
        self.modes = [_FakeMode(0, "Rainbow"), _FakeMode(1, "Direct")]
        self.active_mode = 0
        self.sent_frames: list[tuple[list[tuple[int, int, int]], bool]] = []

    def set_mode(self, mode):
        self.active_mode = mode.id if hasattr(mode, "id") else int(mode)

    def set_colors(self, colors, fast: bool = False):
        self.sent_frames.append(([(c.red, c.green, c.blue) for c in colors], fast))


class _FakeClient:
    def __init__(self, devices):
        self.devices = devices
        self.disconnected = False

    def disconnect(self):
        self.disconnected = True


def test_map_openrgb_matrix_and_send_restore():
    zone = _FakeZone(
        name="Keyboard",
        type=ZoneType.MATRIX,
        num_leds=2,
        matrix_map=[
            [0, None, 1],
            [None, None, None],
        ],
    )
    kb = _FakeDevice("Razer Huntsman", [zone], num_leds=2)
    native_asus = _FakeDevice("ASUS ROG Strix", [_FakeZone("All", ZoneType.SINGLE, 1)], num_leds=1)

    coords = map_openrgb_device_coords(kb)
    assert coords[0] == (0, 0)
    assert coords[1] == (0, 13)

    client = _FakeClient([native_asus, kb])
    clock = [10.0]
    drv = OpenRGBDriver(
        client_factory=lambda: client,
        skip_device_fn=lambda n: "asus" in n.lower(),
        min_interval_s=0.0,
        keepalive_interval_s=0.5,
        delta_threshold=4,
        clock=lambda: clock[0],
    )
    assert drv.connect() is True
    assert drv.device_names == ("Razer Huntsman",)
    assert kb.active_mode == 1  # Direct

    grid = np.zeros((6, 14, 3), dtype=np.uint8)
    grid[:, :7] = (240, 20, 10)
    grid[:, 7:] = (10, 200, 250)
    assert drv.send_grid(grid) is True
    assert len(kb.sent_frames) == 1
    assert kb.sent_frames[0][0] == [(240, 20, 10), (10, 200, 250)]
    assert kb.sent_frames[0][1] is True

    # Identical frame within keepalive window is delta-gated
    clock[0] = 10.1
    assert drv.send_grid(grid) is True
    assert len(kb.sent_frames) == 1

    # After keepalive window elapses, keepalive re-sends frame so firmware stays in Direct mode
    clock[0] = 10.65
    assert drv.send_grid(grid) is True
    assert len(kb.sent_frames) == 2

    drv.restore_and_close()
    assert kb.active_mode == 0
    assert client.disconnected is True
    assert drv.is_connected is False

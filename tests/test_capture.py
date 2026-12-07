import ctypes
from unittest.mock import patch

import numpy as np

from ambisync import capture


def test_list_monitor_targets_parses_multi_gpu_outputs():
    sample = (
        "Device[0] Output[0]: Res:(1920, 1200) Rot:0 Primary:True\n"
        "Device[1] Output[0]: Res:(2560, 1440) Rot:0 Primary:False\n"
    )
    with patch.object(capture.dxcam, "output_info", return_value=sample):
        targets = capture.list_monitor_targets()
    assert targets == [
        ("Display 1 (1920,1200)", 0, 0),
        ("Display 2 (2560,1440)", 1, 0),
    ]


def test_screen_capturer_passes_device_and_output_idx():
    sample = (
        "Device[0] Output[0]: Res:(1920, 1200) Rot:0 Primary:True\n"
        "Device[1] Output[0]: Res:(2560, 1440) Rot:0 Primary:False\n"
    )
    calls = []

    class _FakeCam:
        def grab(self):
            return np.zeros((10, 10, 3), dtype=np.uint8)

        def release(self):
            pass

    def fake_create(**kwargs):
        calls.append(kwargs)
        return _FakeCam()

    with patch.object(capture.dxcam, "output_info", return_value=sample), patch.object(
        capture.dxcam, "create", side_effect=fake_create
    ):
        cap = capture.ScreenCapturer(monitor_index=1)
        assert cap.backend_name == "DXGI"
        assert calls == [{"device_idx": 1, "output_idx": 0, "output_color": "RGB"}]
        cap.close()


def test_gdi_ctypes_64bit_signatures_configured():
    assert capture._user32.GetDC.restype is ctypes.wintypes.HDC
    assert capture._gdi32.CreateCompatibleDC.restype is ctypes.wintypes.HDC
    assert capture._gdi32.CreateCompatibleBitmap.restype is ctypes.wintypes.HBITMAP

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
    # Return BGRA 4-channel frame (B=10, G=20, R=30, A=255) to verify cv2-free conversion
    bgra = np.zeros((108, 192, 4), dtype=np.uint8)
    bgra[:, :, 0] = 10
    bgra[:, :, 1] = 20
    bgra[:, :, 2] = 30
    bgra[:, :, 3] = 255

    class _FakeCam:
        def grab(self):
            return bgra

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
        assert calls == [{"device_idx": 1, "output_idx": 0, "output_color": "BGRA"}]
        rgb = cap.grab()
        assert rgb is not None and rgb.ndim == 3 and rgb.shape[2] == 3
        assert tuple(rgb[0, 0]) == (30, 20, 10)
        cap.close()


def test_gdi_ctypes_64bit_signatures_configured():
    assert capture._user32.GetDC.restype is ctypes.wintypes.HDC
    assert capture._gdi32.CreateCompatibleDC.restype is ctypes.wintypes.HDC
    assert capture._gdi32.CreateCompatibleBitmap.restype is ctypes.wintypes.HBITMAP


def test_screen_capturer_falls_back_to_gdi_when_dxgi_grab_throws():
    sample = "Device[0] Output[0]: Res:(1920, 1200) Rot:0 Primary:True\n"
    create_calls = 0

    class _CrashingCam:
        def grab(self):
            raise RuntimeError("DXGI grab bug")

        def release(self):
            pass

    def fake_create(**_kwargs):
        nonlocal create_calls
        create_calls += 1
        return _CrashingCam()

    gdi_frame = np.full((54, 96, 3), 88, dtype=np.uint8)
    with patch.object(capture.dxcam, "output_info", return_value=sample), patch.object(
        capture.dxcam, "create", side_effect=fake_create
    ), patch.object(capture, "_gdi_grab_rgb", return_value=gdi_frame):
        cap = capture.ScreenCapturer(monitor_index=0)
        assert cap.backend_name == "DXGI"
        # After at most 2 grab failures, it must fall back to GDI instead of looping dxcam.create()
        for _ in range(5):
            res = cap.grab()
        assert cap.backend_name == "GDI"
        assert create_calls <= 2
        assert res is not None and res.shape == (54, 96, 3)
        cap.close()


def test_screen_capturer_retries_dxgi_after_cooldown():
    sample = "Device[0] Output[0]: Res:(1920, 1200) Rot:0 Primary:True\n"
    class _Cam:
        def __init__(self, fail):
            self.fail = fail

        def grab(self):
            if self.fail:
                raise RuntimeError("temporary DXGI failure")
            return np.zeros((54, 96, 4), dtype=np.uint8)

        def release(self):
            pass
    calls = 0
    def create(**_kwargs):
        nonlocal calls
        calls += 1
        return _Cam(fail=calls <= 2)
    now = [100.0]
    with patch.object(capture.dxcam, "output_info", return_value=sample), patch.object(
        capture.dxcam, "create", side_effect=create
    ), patch.object(capture.time, "monotonic", side_effect=lambda: now[0]), patch.object(
        capture, "_gdi_grab_rgb", return_value=np.zeros((54, 96, 3), dtype=np.uint8)
    ):
        cap = capture.ScreenCapturer()
        cap.grab()
        cap.grab()  # second consecutive failure disables DXGI temporarily
        assert cap._dxgi_disabled
        now[0] += 31
        cap.grab()
        assert calls >= 2
        assert not cap._dxgi_disabled
        cap.close()

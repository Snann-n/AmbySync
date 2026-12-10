from pathlib import Path

from ambisync.discovery import (
    classify_hid_devices,
    detect_conflicting_rgb_apps,
    detect_openrgb_detector_overlap,
    disable_openrgb_native_detectors,
)
from ambisync.hid_win32 import HidDeviceInfo


def test_classify_hid_devices_detects_asus_evision_and_external_keyboards():
    infos = [
        HidDeviceInfo(
            path="\\\\?\\hid#asus",
            vid=0x0B05,
            pid=0x19B6,
            usage_page=0xFF31,
            usage=0x0079,
            in_len=64,
            out_len=64,
            feat_len=64,
            product_name="ASUS ROG Keyboard",
        ),
        HidDeviceInfo(
            path="\\\\?\\hid#ronin",
            vid=0x320F,
            pid=0x5055,
            usage_page=0xFF1C,
            usage=0x0092,
            in_len=64,
            out_len=64,
            feat_len=64,
            product_name="EvoFox Ronin",
        ),
        HidDeviceInfo(
            path="\\\\?\\hid#razer_kb",
            vid=0x1532,
            pid=0x028A,
            usage_page=0x0001,
            usage=0x0006,
            in_len=9,
            out_len=2,
            feat_len=0,
            product_name="Razer Huntsman V2",
        ),
    ]

    detected = classify_hid_devices(infos, openrgb_running=False, openrgb_installed=False)
    kinds = {d.kind: d for d in detected}
    assert "asus_aura" in kinds
    assert "evision_v2" in kinds
    assert "external_keyboard" in kinds
    assert kinds["external_keyboard"].needs_driver is True
    assert kinds["asus_aura"].needs_driver is False

    # When OpenRGB is running, external keyboard shouldn't flag missing driver
    detected_with_orgb = classify_hid_devices(infos, openrgb_running=True, openrgb_installed=True)
    ext = [d for d in detected_with_orgb if d.kind == "external_keyboard"][0]
    assert ext.needs_driver is False


def test_classify_evision_matches_other_320f_pids():
    infos = [
        HidDeviceInfo(
            path="\\\\?\\hid#wk870",
            vid=0x320F,
            pid=0x50F6,
            usage_page=0xFF1C,
            usage=0x0092,
            in_len=64,
            out_len=64,
            feat_len=64,
            product_name="KeebMonkey WK870",
        )
    ]
    detected = classify_hid_devices(infos, openrgb_running=False, openrgb_installed=False)
    assert len(detected) == 1
    assert detected[0].kind == "evision_v2"
    assert detected[0].needs_driver is False


def test_is_asus_aura_interface_ignores_hotkey_0076_with_zero_out_len():
    from ambisync.discovery import is_asus_aura_interface

    hotkey_if = HidDeviceInfo(
        path="\\\\?\\hid#asus_76",
        vid=0x0B05,
        pid=0x19B6,
        usage_page=0xFF31,
        usage=0x0076,
        in_len=6,
        out_len=0,
        feat_len=64,
    )
    aura_if = HidDeviceInfo(
        path="\\\\?\\hid#asus_79",
        vid=0x0B05,
        pid=0x19B6,
        usage_page=0xFF31,
        usage=0x0079,
        in_len=32,
        out_len=64,
        feat_len=64,
    )
    assert is_asus_aura_interface(hotkey_if) is False
    assert is_asus_aura_interface(aura_if) is True


def test_detect_conflicts_and_evision_wireless_warning():
    conflicts = detect_conflicting_rgb_apps({"svchost.exe", "LightingService.exe", "SignalRgb.exe"})
    assert "ASUS Armoury Crate LightingService" in conflicts
    assert "SignalRGB" in conflicts

    bt_ronin = HidDeviceInfo(
        path="\\\\?\\hid#ronin_bt",
        vid=0x320F,
        pid=0x5055,
        usage_page=0xFF01,
        usage=0x0001,
        in_len=64,
        out_len=64,
        feat_len=0,
        product_name="EvoFox Ronin Wireless",
    )
    detected = classify_hid_devices([bt_ronin], openrgb_running=False, openrgb_installed=False)
    assert len(detected) == 1
    assert detected[0].kind == "evision_wireless"
    assert "USB" in detected[0].backend


def test_openrgb_detector_overlap_detection_and_disable(tmp_path: Path):
    import json

    cfg = tmp_path / "OpenRGB.json"
    cfg.write_text(
        json.dumps(
            {
                "Detectors": {
                    "ASUS Aura Keyboard": True,
                    "EVision Keyboard": True,
                    "Razer Chroma": True,
                }
            }
        ),
        encoding="utf-8",
    )
    overlap = detect_openrgb_detector_overlap(cfg, asus_native=True, evision_native=True)
    assert set(overlap) == {"ASUS Aura Keyboard", "EVision Keyboard"}

    assert disable_openrgb_native_detectors(cfg, asus_native=True, evision_native=True) is True
    updated = json.loads(cfg.read_text(encoding="utf-8"))
    assert updated["Detectors"]["ASUS Aura Keyboard"] is False
    assert updated["Detectors"]["EVision Keyboard"] is False
    assert updated["Detectors"]["Razer Chroma"] is True
    assert detect_openrgb_detector_overlap(cfg, asus_native=True, evision_native=True) == ()

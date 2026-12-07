import numpy as np

from ambisync.config import PRESETS, SyncSettings
from ambisync.color_engine import (
    ColorPipeline,
    detect_content_box,
    grade_colors,
)


def test_detect_content_box_strips_letterbox_and_pillarbox():
    frame = np.zeros((36, 64, 3), dtype=np.uint8)
    frame[6:30, 8:56] = [180, 90, 40]
    top, bottom, left, right = detect_content_box(frame)
    assert top == 6
    assert bottom == 30
    assert left == 8
    assert right == 56


def test_detect_content_box_safe_on_all_black_frame():
    black = np.zeros((36, 64, 3), dtype=np.uint8)
    top, bottom, left, right = detect_content_box(black)
    assert (top, bottom, left, right) == (0, 36, 0, 64)


def test_spatial_mapping_left_red_right_cyan():
    frame = np.zeros((36, 64, 3), dtype=np.uint8)
    frame[:, :32] = [240, 20, 10]
    frame[:, 32:] = [10, 210, 240]

    pipeline = ColorPipeline()
    settings = SyncSettings(
        vibrancy=1.2,
        gamma=1.0,
        brightness=1.0,
        smoothness=1.0,
        scene_cut_alpha=1.0,
        dark_floor=0,
        black_bar_crop=False,
    )
    res = pipeline.process(frame, settings)
    assert res.ronin_grid.shape == (6, 14, 3)
    assert res.asus_zones.shape == (8, 3)

    # Left half of Ronin and ASUS zones 0..1 / 4..5 should be red-dominant
    assert res.ronin_grid[:, :6, 0].mean() > 180
    assert res.ronin_grid[:, :6, 2].mean() < 50
    assert res.asus_zones[0, 0] > 180 and res.asus_zones[0, 2] < 50
    assert res.asus_zones[4, 0] > 180 and res.asus_zones[4, 2] < 50

    # Right half of Ronin and ASUS zones 2..3 / 6..7 should be cyan-dominant
    assert res.ronin_grid[:, 8:, 2].mean() > 180
    assert res.ronin_grid[:, 8:, 0].mean() < 50
    assert res.asus_zones[3, 2] > 180 and res.asus_zones[3, 0] < 50
    assert res.asus_zones[7, 2] > 180 and res.asus_zones[7, 0] < 50


def test_lightbar_ignores_dark_subtitle_taskbar_strip():
    frame = np.zeros((36, 64, 3), dtype=np.uint8)
    # Bright red anime action in middle-lower region, dark taskbar/subtitles at very bottom
    frame[12:28, :] = [240, 20, 20]
    frame[30:36, :] = [15, 15, 15]
    pipeline = ColorPipeline()
    res = pipeline.process(frame, PRESETS["Anime"])
    # All 4 lightbar zones (4..7) should stay vibrant red rather than dimming to taskbar grey
    assert res.asus_zones[4:8, 0].min() > 150


def test_grade_colors_boosts_vibrancy_and_respects_floor():
    muted = np.array([[100, 80, 80], [0, 0, 0]], dtype=np.uint8)
    boosted = grade_colors(muted, vibrancy=1.6, gamma=1.0, brightness=1.0, dark_floor=10)
    # Channel spread (R - B) should increase with vibrancy > 1.0
    assert int(boosted[0, 0]) - int(boosted[0, 2]) > 20
    # Dark pixel gets subtle ambient floor (at least dark_floor on dominant/neutral base)
    assert boosted[1].max() >= 10


def test_dual_rate_smoothing_and_sustained_black():
    pipeline = ColorPipeline()
    settings = PRESETS["Anime"]
    dim = np.full((36, 64, 3), 40, dtype=np.uint8)
    bright = np.full((36, 64, 3), 240, dtype=np.uint8)

    r1 = pipeline.process(dim, settings)
    # Subtle change -> smoothed slowly (only moves a small fraction toward lifted 66)
    slight = np.full((36, 64, 3), 52, dtype=np.uint8)
    r2 = pipeline.process(slight, settings)
    assert 0 < (r2.asus_zones.mean() - r1.asus_zones.mean()) < 6

    # Sharp scene cut -> snaps much faster toward bright
    r3 = pipeline.process(bright, settings)
    assert (r3.asus_zones.mean() - r2.asus_zones.mean()) > 100

    # Sustained pure black triggers flag only after threshold frames
    black = np.zeros((36, 64, 3), dtype=np.uint8)
    last = None
    for idx in range(95):
        last = pipeline.process(black, settings)
        if idx < 10:
            assert last.is_sustained_black is False
    assert last is not None and last.is_sustained_black is True

from ambisync.ui import create_tray_icon_image


def test_tray_icon_renders_active_and_paused():
    active = create_tray_icon_image(paused=False)
    paused = create_tray_icon_image(paused=True)
    assert active.size == (64, 64)
    assert paused.size == (64, 64)
    assert active.tobytes() != paused.tobytes()

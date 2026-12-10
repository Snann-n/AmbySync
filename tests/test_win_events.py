from unittest.mock import patch

from ambisync.win_events import (
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    PBT_APMRESUMEAUTOMATIC,
    PBT_APMSUSPEND,
    WM_HOTKEY,
    WM_POWERBROADCAST,
    WM_WTSSESSION_CHANGE,
    WTS_SESSION_LOCK,
    WTS_SESSION_UNLOCK,
    WinEventMonitor,
)


def test_win_event_monitor_dispatches_lock_unlock_sleep_and_hotkey():
    events: list[str] = []
    mon = WinEventMonitor(
        on_lock=lambda: events.append("lock"),
        on_unlock=lambda: events.append("unlock"),
        on_hotkey=lambda: events.append("hotkey"),
    )

    assert mon._handle_message(0, WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, 0) == 0
    assert mon._handle_message(0, WM_WTSSESSION_CHANGE, WTS_SESSION_UNLOCK, 0) == 0
    assert mon._handle_message(0, WM_POWERBROADCAST, PBT_APMSUSPEND, 0) == 1
    assert mon._handle_message(0, WM_POWERBROADCAST, PBT_APMRESUMEAUTOMATIC, 0) == 1
    assert mon._handle_message(0, WM_HOTKEY, mon.HOTKEY_ID, 0) == 0

    assert events == ["lock", "unlock", "lock", "unlock", "hotkey"]
    assert (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT) == (0x0002 | 0x0004 | 0x4000)


def test_win_event_monitor_graceful_stop_when_unstarted():
    mon = WinEventMonitor()
    with patch("ambisync.win_events._user32"):
        mon.stop()

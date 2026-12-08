from unittest.mock import patch

from ambisync import hid_win32
from ambisync.hid_win32 import HidHandle


def test_hid_handle_reuses_overlapped_events_and_cleans_up():
    created_events = []

    def fake_create_event(*_args):
        eid = 1000 + len(created_events) + 1
        created_events.append(eid)
        return eid

    closed_handles = []

    def fake_close(h):
        closed_handles.append(h)
        return 1

    with patch.object(hid_win32._kernel32, "CreateFileW", return_value=777), patch.object(
        hid_win32._kernel32, "CreateEventW", side_effect=fake_create_event
    ), patch.object(hid_win32._kernel32, "ResetEvent", return_value=1), patch.object(
        hid_win32._kernel32, "WriteFile", return_value=1
    ), patch.object(
        hid_win32._kernel32, "ReadFile", return_value=1
    ), patch.object(
        hid_win32._kernel32, "CloseHandle", side_effect=fake_close
    ):
        # WriteFile/ReadFile immediate sync path sets transferred count via byref?
        # Even simpler: test _ensure_event reuse and close() lifecycle directly too
        h = HidHandle("\\\\?\\hid#fake")
        assert h.open() is True
        ev_w1 = h._ensure_event("_write_event")
        ev_w2 = h._ensure_event("_write_event")
        ev_r1 = h._ensure_event("_read_event")
        ev_r2 = h._ensure_event("_read_event")
        assert ev_w1 == ev_w2
        assert ev_r1 == ev_r2
        assert ev_w1 != ev_r1
        assert len(created_events) == 2
        h.close()
        assert set(closed_handles) == {777, ev_w1, ev_r1}

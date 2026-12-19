import json
from pathlib import Path

from ambisync.config import (
    PRESETS,
    GHelperState,
    SyncSettings,
    autostart_command,
    is_autostart_enabled,
    load_user_settings,
    read_ghelper_state,
    save_user_settings,
    set_autostart_enabled,
)


def test_presets_cover_anime_cinema_gaming_chill():
    assert set(PRESETS.keys()) == {"Anime", "Cinema", "Gaming", "Chill"}
    anime = PRESETS["Anime"]
    assert anime.black_bar_crop is True
    assert anime.vibrancy == 1.45
    assert anime.dark_floor >= 1
    assert 0.0 < anime.smoothness < 1.0
    assert PRESETS["Gaming"].black_bar_crop is False


def test_read_ghelper_state_gradient_not_polling(tmp_path: Path):
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps({"aura_mode": 24, "aura_color": -65281, "aura_color2": -16711681, "aura_speed": 1}),
        encoding="utf-8",
    )
    state = read_ghelper_state(cfg)
    assert isinstance(state, GHelperState)
    assert state.aura_mode == 24
    assert state.is_polling_conflict is False
    assert state.color1 == (255, 0, 255)
    assert state.color2 == (0, 255, 255)
    assert state.speed == 1


def test_read_ghelper_state_detects_polling_modes(tmp_path: Path):
    for mode in (20, 21, 22, 23, 25, 26, 27):
        cfg = tmp_path / f"cfg_{mode}.json"
        cfg.write_text(json.dumps({"aura_mode": mode}), encoding="utf-8")
        assert read_ghelper_state(cfg).is_polling_conflict is True


def test_read_ghelper_state_handles_missing_or_corrupt(tmp_path: Path):
    missing = read_ghelper_state(tmp_path / "nope.json")
    assert missing.aura_mode == 0
    assert missing.is_polling_conflict is False
    assert missing.color1 == (180, 220, 255)

    corrupt = tmp_path / "bad.json"
    corrupt.write_text("{not valid json", encoding="utf-8")
    parsed = read_ghelper_state(corrupt)
    assert parsed.is_polling_conflict is False
    assert parsed.color1 == (180, 220, 255)


def test_save_and_load_user_settings_round_trip(tmp_path: Path):
    settings_path = tmp_path / "AmbiSync" / "settings.json"
    custom = SyncSettings(
        preset="Cinema",
        vibrancy=1.32,
        gamma=0.88,
        brightness=0.85,
        smoothness=0.18,
        scene_cut_alpha=0.52,
        dark_floor=5,
        black_bar_crop=True,
        target_fps=45,
        monitor_index=1,
        asus_enabled=False,
        ronin_enabled=True,
        asus_brightness=0.75,
        ronin_brightness=0.60,
    )
    save_user_settings(custom, settings_path)
    loaded = load_user_settings(settings_path)
    assert loaded == custom
    assert load_user_settings(tmp_path / "missing.json") == PRESETS["Anime"]


def test_load_user_settings_validates_numeric_and_boolean_fields(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"target_fps": 10000, "monitor_index": -4, "brightness": 99,
                                "dark_floor": 999, "asus_enabled": "false", "black_bar_crop": False,
                                "preset": "unknown"}), encoding="utf-8")
    loaded = load_user_settings(path)
    assert loaded.target_fps == 90
    assert loaded.monitor_index == 0
    assert loaded.brightness == 2.0
    assert loaded.dark_floor == 255
    assert loaded.asus_enabled is True
    assert loaded.black_bar_crop is False
    assert loaded.preset == "Anime"


def test_app_profiles_settings_round_trip_and_validation(tmp_path: Path):
    path = tmp_path / "profiles.json"
    settings = SyncSettings(app_profiles_enabled=True, app_profiles={"vlc.exe": "Anime", "mpv.exe": "pause"})
    save_user_settings(settings, path)
    assert load_user_settings(path) == settings
    path.write_text(json.dumps({"app_profiles_enabled": True, "app_profiles": {
        "CODE.EXE": "Chill", "bad.exe": "unknown", "mpv.exe": "pause"
    }}), encoding="utf-8")
    loaded = load_user_settings(path)
    assert loaded.app_profiles == {"code.exe": "Chill", "mpv.exe": "pause"}


def test_autostart_registry_helpers_round_trip():
    import winreg
    from unittest.mock import patch

    store: dict[str, str] = {}

    class _FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_open(_root, _subkey, _res=0, _acc=0):
        return _FakeKey()

    def fake_create(_root, _subkey):
        return _FakeKey()

    def fake_query(_key, name):
        if name not in store:
            raise FileNotFoundError
        return (store[name], winreg.REG_SZ)

    def fake_set(_key, name, _res, _typ, val):
        store[name] = val

    def fake_del(_key, name):
        if name not in store:
            raise FileNotFoundError
        del store[name]

    with patch.object(winreg, "OpenKey", side_effect=fake_open), patch.object(
        winreg, "CreateKeyEx", side_effect=fake_create
    ), patch.object(winreg, "QueryValueEx", side_effect=fake_query), patch.object(
        winreg, "SetValueEx", side_effect=fake_set
    ), patch.object(winreg, "DeleteValue", side_effect=fake_del):
        assert is_autostart_enabled() is False
        cmd = autostart_command()
        assert "--minimized" in cmd
        assert set_autostart_enabled(True, command=cmd) is True
        assert is_autostart_enabled() is True
        assert set_autostart_enabled(False) is True
        assert is_autostart_enabled() is False

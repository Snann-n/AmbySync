import json
from pathlib import Path

from ambisync.config import (
    PRESETS,
    GHelperState,
    SyncSettings,
    load_user_settings,
    read_ghelper_state,
    save_user_settings,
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
    )
    save_user_settings(custom, settings_path)
    loaded = load_user_settings(settings_path)
    assert loaded == custom
    assert load_user_settings(tmp_path / "missing.json") == PRESETS["Anime"]

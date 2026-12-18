from overlay.window import OverlaySettings, load_settings, save_settings


def test_overlay_settings_round_trip(tmp_path):
    path = tmp_path / "overlay.json"
    settings = OverlaySettings(
        background="#112233",
        opacity=0.62,
        font_color="#ffeeaa",
        font_opacity=0.75,
        font_size=20,
        position="top-center",
        display_mode="opponent",
        live_output=True,
    )
    save_settings(path, settings)
    loaded = load_settings(path)
    assert loaded == settings


def test_overlay_settings_missing_file_uses_defaults(tmp_path):
    loaded = load_settings(tmp_path / "missing.json")
    assert loaded.display_mode == "both"
    assert loaded.background == "#1c1c1e"
    assert loaded.font_color == "#ffffff"
    assert loaded.font_opacity == 1.0
    assert loaded.opponent_translation_only is False

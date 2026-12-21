import json

from growthcurve_app import settings_preset


def test_settings_round_trip_without_data():
    state = {
        "opt_outlier_method": "ECOD",
        "outlier_method": "ECOD",
        "batch_min_fold": 1.3,
        "analysis_drop_margin": 2,
        "analysis_saved_options": {"dilutions": {"min_window_hours": 0.75}},
        "df_rolling": object(),  # data: not a setting
        "custom_id": "exp1",
    }
    text = settings_preset.to_json(state)
    data = json.loads(text)
    assert data["format"] == "autogrowth-settings"
    assert set(data["settings"]) == {
        "opt_outlier_method",
        "outlier_method",
        "batch_min_fold",
        "analysis_drop_margin",
        "analysis_saved_options",
    }
    new = {"custom_id": "exp2"}
    applied, warnings = settings_preset.load(new, text)
    assert warnings == [] and len(applied) == 5
    assert new["batch_min_fold"] == 1.3 and new["custom_id"] == "exp2"
    assert new["analysis_saved_options"] == {"dilutions": {"min_window_hours": 0.75}}


def test_load_ignores_unknown_keys_and_other_files():
    text = json.dumps(
        {
            "format": "autogrowth-settings",
            "version": 1,
            "settings": {"df_rolling": 1, "opt_fill_na": True},
        }
    )
    state = {}
    applied, warnings = settings_preset.load(state, text)
    assert applied == ["opt_fill_na"] and state == {"opt_fill_na": True}
    assert warnings == ["Ignored unknown keys: df_rolling"]
    assert settings_preset.load({}, "{}")[1] == ["Not an AutoGrowth settings file."]
    assert settings_preset.load({}, "not json")[1][0].startswith("Not a settings file")


def test_fresh_load_clears_the_session_only_for_a_settings_file():
    text = json.dumps(
        {
            "format": "autogrowth-settings",
            "version": 1,
            "settings": {"batch_min_fold": 1.3},
        }
    )
    state = {"df_rolling": 1, "analysis_curves": {}, "batch_min_fold": 1.8}
    assert settings_preset.load(state, "not json", fresh=True)[0] == []
    assert state == {"df_rolling": 1, "analysis_curves": {}, "batch_min_fold": 1.8}

    applied, warnings = settings_preset.load(state, text, fresh=True)
    assert (applied, warnings) == (["batch_min_fold"], [])
    assert state == {"batch_min_fold": 1.3}

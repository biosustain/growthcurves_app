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


def _preset(settings) -> str:
    return json.dumps(
        {"format": "autogrowth-settings", "version": 1, "settings": settings}
    )


def test_a_malformed_preset_leaves_the_session_unchanged():
    before = {"df_rolling": 1, "analysis_curves": {"c": {}}, "batch_min_fold": 1.8}
    for text in (
        _preset(["batch_min_fold"]),  # settings not a mapping
        _preset("batch_min_fold"),
        _preset({"batch_min_fold": "abc"}),  # no usable setting
        _preset({"opt_round_time": 2, "opt_outlier_method": "Z-score"}),
        _preset({"analysis_saved_options": ["batch"]}),
        _preset({}),
    ):
        state = dict(before)
        applied, warnings = settings_preset.load(state, text, fresh=True)
        assert applied == [] and warnings, text
        assert state == before, text


def test_settings_are_checked_against_their_widgets():
    state = {"df_rolling": 1}
    text = _preset(
        {
            "batch_min_fold": "abc",  # text for a number input
            "batch_window_points": 7.0,  # whole number as float: int input
            "batch_min_od_increase": 0,  # int for a float input
            "opt_round_time": 2,  # below the input's minimum
            "opt_outlier_method": "IQR",
            "opt_fill_na": "yes",  # not a checkbox value
            "opt_aggregate_high_frequency_raw_data_pill": None,
            "analysis_dilution_mode": "auto",
            "analysis_saved_options": {"dilutions": {"batch_min_fold": [1]}},
            "batch_unknown_widget": {"a": 1},  # no contract: single values only
        }
    )
    applied, warnings = settings_preset.load(state, text, fresh=True)
    assert state == {
        "batch_window_points": 7,
        "batch_min_od_increase": 0.0,
        "opt_outlier_method": "IQR",
        "opt_aggregate_high_frequency_raw_data_pill": None,
        "analysis_dilution_mode": "auto",
    }
    assert isinstance(state["batch_window_points"], int)
    assert isinstance(state["batch_min_od_increase"], float)
    assert sorted(applied) == sorted(state)
    ignored = {w.split(" = ")[0].removeprefix("Ignored setting ") for w in warnings}
    assert ignored == {
        "batch_min_fold",
        "opt_round_time",
        "opt_fill_na",
        "analysis_saved_options",
        "batch_unknown_widget",
    }


def test_the_experiment_id_is_not_part_of_a_preset():
    state = {"opt_custom_id": "exp1", "custom_id": "exp1", "opt_fill_na": True}
    assert "opt_custom_id" not in json.loads(settings_preset.to_json(state))["settings"]

    new = {"custom_id": "exp2"}
    applied, warnings = settings_preset.load(
        new, _preset({"opt_custom_id": "exp1", "opt_fill_na": True})
    )
    assert applied == ["opt_fill_na"] and new == {
        "custom_id": "exp2",
        "opt_fill_na": True,
    }
    assert warnings == ["Ignored unknown keys: opt_custom_id"]

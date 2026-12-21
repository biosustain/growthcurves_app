"""User feedback items (letters as in feedback_plan.md)."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

REPO = Path(__file__).resolve().parents[2]
START = pd.Timestamp("2025-06-16 18:00:00")


def _logistic(t, r=0.8, k=1.0, n0=0.02):
    return k / (1 + (k / n0 - 1) * np.exp(-r * t))


def _sawtooth(t, period=2.0, lo=0.3, mu=0.35):
    """Turbidostat-like reads: exponential growth from lo, diluted back every
    ``period`` hours (a read or two on the way down)."""
    phase = np.mod(t, period)
    return lo * np.exp(mu * phase)


def _page(monkeypatch, df):
    monkeypatch.chdir(REPO)
    app = AppTest.from_file(
        str(REPO / "AutoGrowth/1_growth_analysis.py"), default_timeout=90
    )
    app.session_state["df_rolling"] = df
    app.run()
    assert not app.exception
    return app


def _run(app):
    next(b for b in app.button if b.label == "Run Analysis").click().run()
    assert not app.exception
    return app


def _turbidostat_df():
    t = np.arange(0, 12, 2 / 60)  # a read every 2 min, 6 windows
    return pd.DataFrame({"r1": _sawtooth(t), "r2": _sawtooth(t, mu=0.3)}, index=t)


def test_h_iqr_outlier_removal_is_the_default(monkeypatch):
    monkeypatch.chdir(REPO)
    index = pd.date_range(START, periods=241, freq="300s")
    t = np.linspace(0, 20, 241)
    wide = pd.DataFrame({"r1": _logistic(t)}, index=index)
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=60)
    app.session_state["df_raw_od_data"] = wide.reset_index()
    app.session_state["df_wide_raw_od_data"] = wide
    app.session_state["start_time"] = START
    app.session_state["reactor_type"] = "PioReactor"
    app.run()
    assert not app.exception
    method = next(s for s in app.selectbox if s.label == "Outlier detection method")
    assert method.value == "IQR"


def test_f_skip_first_and_last_window(monkeypatch):
    app = _page(monkeypatch, _turbidostat_df())
    app.pills(key="analysis_dilution_mode").set_value("auto").run()
    _run(app)
    all_curves = app.session_state["analysis_curves"]
    n = sum(c["reactor"] == "r1" for c in all_curves.values())
    assert n >= 4

    app.checkbox(key="analysis_skip_first").check()
    app.checkbox(key="analysis_skip_last").check().run()
    _run(app)
    curves = [c for c in app.session_state["analysis_curves"].values()]
    r1 = sorted((c["start"], c["end"]) for c in curves if c["reactor"] == "r1")
    assert len(r1) == n - 2
    first = min(c["start"] for c in all_curves.values() if c["reactor"] == "r1")
    last = max(c["end"] for c in all_curves.values() if c["reactor"] == "r1")
    assert r1[0][0] > first and r1[-1][1] < last


def test_e_batch_curves_show_mu_with_od(monkeypatch):
    t = np.linspace(0, 20, 241)
    app = _run(_page(monkeypatch, pd.DataFrame({"r1": _logistic(t)}, index=t)))
    assert app.session_state["analysis_show_mu_plot"] is True
    assert app.session_state["analysis_show_od_in_derivative"] is True
    assert any(r.label.startswith("μ from the data") for r in app.radio)


def test_e_mu_plot_with_od_on_a_second_axis(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    import check_fit_plots

    t = np.linspace(0, 20, 241)
    y = _logistic(t)
    plate = check_fit_plots.as_plate(
        "r1", t, y, stats={}, fit_result=None, window_points=5
    )
    gs = plate["growth_stats"]["r1"]
    fig = check_fit_plots.plot_derivative_metric(
        plate, "r1", metric="mu", gs=gs, show_od=True
    )
    od = [tr for tr in fig.data if tr.name == "OD"]
    assert len(od) == 1 and od[0].yaxis == "y2" and fig.data[0].name == "OD"
    np.testing.assert_allclose(np.asarray(od[0].y, dtype=float), y)
    assert fig.layout.yaxis2.overlaying == "y"
    plain = check_fit_plots.plot_derivative_metric(plate, "r1", metric="mu", gs=gs)
    assert not any(tr.name == "OD" for tr in plain.data)


def test_h_iqr_window_shrinks_for_short_series(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    from process_data import detect_outliers_column, fitting_iqr_window

    assert fitting_iqr_window(1000, 21) == 21
    assert fitting_iqr_window(12, 21) == 9  # needs 12 >= 1.5 * 9 - 1
    assert fitting_iqr_window(2, 21) == 0
    y = pd.Series(np.r_[np.linspace(0.1, 0.2, 12), 5.0, np.linspace(0.2, 0.3, 3)])
    mask = detect_outliers_column(y, method="iqr", window_size=21, factor=1.5)
    assert mask.tolist() == [False] * 12 + [True] + [False] * 3
    assert not detect_outliers_column(y[:2], method="iqr", window_size=21).any()


def test_g_margin_leaves_out_reads_around_each_dilution(monkeypatch):
    app = _page(monkeypatch, _turbidostat_df())
    app.pills(key="analysis_dilution_mode").set_value("auto").run()
    margin = app.number_input(key="analysis_drop_margin")
    assert margin.value == 3
    margin.set_value(0).run()
    _run(app)
    plain = app.session_state["analysis_dilutions"]["r1"]
    margin.set_value(3).run()
    _run(app)
    wide = app.session_state["analysis_dilutions"]["r1"]
    assert len(wide) == len(plain)
    step = 2 / 60  # read spacing
    for (p0, e0), (p1, e1) in zip(plain, wide, strict=True):
        if p0 > 0:
            assert abs((p0 - p1) - 3 * step) < 1e-6
        if e0 < 11.9:
            assert abs((e1 - e0) - 3 * step) < 1e-6


def _calibrated_upload_app(monkeypatch):
    """Upload page with linear reads 0.1..2.1 over 20 h and a calibration table."""
    monkeypatch.chdir(REPO)
    index = pd.date_range(START, periods=201, freq="360s")  # 20 h
    wide = pd.DataFrame({"r1": np.linspace(0.1, 2.1, 201)}, index=index)
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=60)
    app.session_state["df_raw_od_data"] = wide.reset_index()
    app.session_state["df_wide_raw_od_data"] = wide
    app.session_state["start_time"] = START
    app.session_state["reactor_type"] = "PioReactor"
    app.session_state["df_od_adjustment"] = pd.DataFrame(
        {"reactor": ["r1", "r1"], "od": [0.05, 1.0]}
    )
    app.session_state["od_adjustment_upload_name"] = "calibration.csv"
    app.run()
    assert not app.exception
    return app


def _apply(app):
    next(
        b for b in app.button if b.label == "Apply options to uploaded data"
    ).click().run()
    assert not app.exception


def _first_last(app):
    s = app.session_state["df_rolling"]["r1"].dropna()
    return round(float(s.iloc[0]), 6), round(float(s.iloc[-1]), 6)


def test_k_calibration_uses_the_reads_in_the_time_windows(monkeypatch):
    app = _calibrated_upload_app(monkeypatch)
    _apply(app)
    assert _first_last(app) == (0.05, 1.0)

    # narrowing the window after Apply recalibrates on the reads left
    next(s for s in app.slider if s.label == "Global time window (hours)").set_value(
        (5.0, 15.0)
    ).run()
    assert not app.exception
    assert _first_last(app) == (0.05, 1.0)
    df = app.session_state["df_rolling"]["r1"].dropna()
    assert df.index.min() >= 5.0 and df.index.max() <= 15.0
    assert app.session_state["is_df_rolling_adjusted"] is True
    # and the calibration plot is shown in Step 3
    titles = [
        json.loads(c.proto.spec)["layout"]["title"]["text"]
        for c in app.get("plotly_chart")
    ]
    assert any(t.startswith("OD calibration – r1") for t in titles)


def test_k_sessions_saved_before_are_not_calibrated_twice(monkeypatch):
    app = _calibrated_upload_app(monkeypatch)
    _apply(app)
    calibrated = app.session_state["df_rolling"]
    # an older session: its df_processed is already calibrated, no flag
    del app.session_state["df_processed_calibrated"]
    app.session_state["df_processed"] = calibrated
    next(s for s in app.slider if s.label == "Global time window (hours)").set_value(
        (5.0, 15.0)
    ).run()
    assert not app.exception
    df = app.session_state["df_rolling"]["r1"].dropna()
    pd.testing.assert_series_equal(
        df, calibrated["r1"].loc[df.index], check_names=False
    )


def test_j_settings_apply_to_all_windows_of_a_reactor(monkeypatch):
    app = _page(monkeypatch, _turbidostat_df())
    app.pills(key="analysis_dilution_mode").set_value("auto").run()
    _run(app)
    curves = app.session_state["analysis_curves"]
    cid = app.session_state["analysis_curve"]
    reactor = curves[cid]["reactor"]
    app.number_input(key=f"an_min_od_increase__{cid}").set_value(0.015).run()
    next(
        b for b in app.button if b.label == "Re-analyse all windows of this reactor"
    ).click().run()
    assert not app.exception

    curves = app.session_state["analysis_curves"]
    own = [k for k, c in curves.items() if c["reactor"] == reactor]
    other = [k for k, c in curves.items() if c["reactor"] != reactor]
    assert len(own) > 1 and other
    assert all(curves[k]["params"].get("min_od_increase") == 0.015 for k in own)
    assert all("min_od_increase" not in curves[k]["params"] for k in other)
    assert all(app.session_state[f"an_min_od_increase__{k}"] == 0.015 for k in own)


def test_n_settings_preset_sets_both_pages(monkeypatch):
    monkeypatch.chdir(REPO)
    preset = json.dumps(
        {
            "format": "autogrowth-settings",
            "version": 1,
            "settings": {
                "opt_outlier_method": "ECOD",
                "outlier_method": "ECOD",
                "batch_min_fold": 1.3,
                "analysis_dilution_mode": "auto",
                "analysis_drop_margin": 5,
            },
        }
    ).encode()

    class Upload:
        def getvalue(self):
            return preset

    t = np.linspace(0, 20, 241)
    index = pd.date_range(START, periods=241, freq="300s")
    wide = pd.DataFrame({"r1": _logistic(t)}, index=index)
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=60)
    app.session_state["df_raw_od_data"] = wide.reset_index()
    app.session_state["df_wide_raw_od_data"] = wide
    app.session_state["start_time"] = START
    app.session_state["reactor_type"] = "PioReactor"
    app.run()
    from growthcurve_app import settings_preset

    applied, _ = settings_preset.load(app.session_state, Upload().getvalue())
    assert len(applied) == 5
    app.run()
    assert not app.exception
    method = next(s for s in app.selectbox if s.label == "Outlier detection method")
    assert method.value == "ECOD"

    app.switch_page("1_growth_analysis.py")
    app.session_state["df_rolling"] = pd.DataFrame({"r1": _logistic(t)}, index=t)
    app.run()
    assert not app.exception
    assert app.pills(key="analysis_dilution_mode").value == "auto"
    assert app.number_input(key="analysis_drop_margin").value == 5
    assert app.number_input(key="batch_min_fold").value == 1.3
    assert not [w for w in app.warning if "Session State" in str(w.value)]


def test_l_exact_timestamps_are_kept_by_the_readers(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    from process_data import read_chibio_csv, read_pioreactor_csv

    csv = tmp_path / "pio.csv"
    pd.DataFrame(
        {
            "timestamp_localtime": ["2025-06-16 18:00:01.4", "2025-06-16 18:00:02.4"],
            "pioreactor_unit": ["P1", "P1"],
            "od_reading": [0.1, 0.2],
        }
    ).to_csv(csv, index=False)
    rounded, _ = read_pioreactor_csv(str(csv), round_time=5)
    exact, _ = read_pioreactor_csv(str(csv), round_time=5, exact=True)
    assert rounded["timestamp_rounded"].nunique() == 1  # both round to 18:00:00
    assert exact["timestamp_rounded"].tolist() == exact["timestamp_localtime"].tolist()

    chibio = tmp_path / "M0.csv"
    pd.DataFrame({"exp_time": [1.4, 3.9], "od_measured": [0.1, 0.2]}).to_csv(
        chibio, index=False
    )
    df, _ = read_chibio_csv([chibio], round_time=5, exact=True)
    assert df["elapsed_time_in_seconds"].tolist() == [1.4, 3.9]


def test_l_filters_use_each_reactors_own_reads_with_exact_timestamps(monkeypatch):
    """Two reactors read at alternating times: every other row is missing for
    each, which IQR windows over rows and forward filling must not see."""
    monkeypatch.chdir(REPO)
    n = 120
    t1 = pd.date_range(START, periods=n, freq="60s")
    t2 = t1 + pd.Timedelta("30s")
    y = np.linspace(0.1, 0.5, n)
    y1 = y.copy()
    y1[60] = 3.0  # an outlier of r1
    wide = pd.concat(
        [pd.Series(y1, index=t1, name="r1"), pd.Series(y, index=t2, name="r2")], axis=1
    ).sort_index()
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=60)
    app.session_state["df_raw_od_data"] = wide.reset_index()
    app.session_state["df_wide_raw_od_data"] = wide
    app.session_state["start_time"] = START
    app.session_state["reactor_type"] = "PioReactor"
    app.session_state["opt_exact_timestamps"] = True
    app.session_state["opt_fill_na"] = True
    app.run()
    assert not app.exception
    _apply(app)

    df = app.session_state["df_rolling"]
    # each reactor keeps only its own read times, with its outlier filled
    assert df["r1"].notna().sum() == n and df["r2"].notna().sum() == n
    masked = app.session_state["masked"]
    assert masked["r1"].sum() == 1 and masked["r2"].sum() == 0
    assert df["r1"].dropna().max() < 1


SETTINGS = {
    "analysis_dilution_mode": "auto",
    "analysis_detection_k": 5.0,
    "analysis_drop_margin": 4,
    "analysis_skip_first": True,
    "batch_model_family": "Phenomenological parametric",
    "batch_min_fold": 1.7,
}


def _settings(app):
    return {k: app.session_state[k] for k in SETTINGS if k in app.session_state}


def _analysis_app(monkeypatch):
    monkeypatch.chdir(REPO)
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=90)
    app.run()
    app.switch_page("1_growth_analysis.py")
    app.session_state["df_rolling"] = _turbidostat_df()
    app.run()
    assert not app.exception
    return app


def test_analysis_settings_are_kept_between_pages(monkeypatch):
    app = _analysis_app(monkeypatch)
    app.pills(key="analysis_dilution_mode").set_value("auto").run()
    app.number_input(key="analysis_detection_k").set_value(5.0).run()
    app.number_input(key="analysis_drop_margin").set_value(4).run()
    app.checkbox(key="analysis_skip_first").check().run()
    app.selectbox(key="batch_model_family").set_value(
        "Phenomenological parametric"
    ).run()
    app.number_input(key="batch_min_fold").set_value(1.7).run()

    app.switch_page("3_comparative_plots.py").run()
    app.switch_page("1_growth_analysis.py").run()
    assert not app.exception
    assert _settings(app) == SETTINGS
    assert app.number_input(key="batch_min_fold").value == 1.7


def test_curve_parameters_are_remembered_for_batch_and_dilutions(monkeypatch):
    """Uploaded events and automatic detection share their parameters."""
    app = _analysis_app(monkeypatch)
    app.number_input(key="batch_min_fold").set_value(1.8).run()
    app.pills(key="analysis_dilution_mode").set_value("events").run()
    assert app.number_input(key="batch_min_fold").value == 1.1  # default
    app.number_input(key="batch_min_fold").set_value(1.2).run()
    app.pills(key="analysis_dilution_mode").set_value("auto").run()
    assert app.number_input(key="batch_min_fold").value == 1.2  # shared
    app.number_input(key="batch_min_fold").set_value(1.3).run()
    app.number_input(key="analysis_detection_k").set_value(6.0).run()
    # leave with the detection threshold hidden: it is kept all the same
    app.pills(key="analysis_dilution_mode").set_value("none").run()
    assert app.number_input(key="batch_min_fold").value == 1.8

    app.switch_page("3_comparative_plots.py").run()
    app.switch_page("1_growth_analysis.py").run()
    for mode, fold in [("none", 1.8), ("events", 1.3), ("auto", 1.3)]:
        app.pills(key="analysis_dilution_mode").set_value(mode).run()
        assert not app.exception
        assert app.number_input(key="batch_min_fold").value == fold
    assert app.number_input(key="analysis_detection_k").value == 6.0


def test_uploaded_dilution_events_are_the_default_mode(monkeypatch):
    app = _analysis_app(monkeypatch)
    assert app.pills(key="analysis_dilution_mode").value == "none"
    app.number_input(key="batch_min_fold").set_value(1.8).run()

    # an events file uploaded on the Upload Data page selects it
    app.session_state["turbidostat_meta_upload_bytes"] = b"timestamp,unit\n1,a\n"
    app.switch_page("3_comparative_plots.py").run()
    app.switch_page("1_growth_analysis.py").run()
    assert not app.exception
    assert app.pills(key="analysis_dilution_mode").value == "events"
    assert app.number_input(key="batch_min_fold").value == 1.1  # dilution default

    # another choice for the same file is kept
    app.pills(key="analysis_dilution_mode").set_value("none").run()
    app.switch_page("3_comparative_plots.py").run()
    app.switch_page("1_growth_analysis.py").run()
    assert app.pills(key="analysis_dilution_mode").value == "none"
    assert app.number_input(key="batch_min_fold").value == 1.8

    # a new events file selects it again
    app.session_state["turbidostat_meta_upload_bytes"] = b"timestamp,unit\n2,a\n"
    app.run()
    assert app.pills(key="analysis_dilution_mode").value == "events"


def test_loading_settings_starts_a_fresh_session(monkeypatch):
    from growthcurve_app import settings_preset

    app = _analysis_app(monkeypatch)
    next(b for b in app.button if b.label == "Run Analysis").click().run()
    assert app.session_state["analysis_curves"]
    preset = json.dumps(
        {
            "format": "autogrowth-settings",
            "version": 1,
            "settings": {"batch_min_fold": 1.3, "analysis_drop_margin": 5},
        }
    ).encode()
    # AppTest cannot fill a file uploader
    monkeypatch.setattr(settings_preset, "_uploaded", lambda: preset)
    app.switch_page("0_upload_data.py").run()
    assert not app.exception
    app.button(key="load_settings_preset").click().run()
    assert not app.exception
    assert any("Loaded 2 settings" in s.value for s in app.success)
    for key in ("df_rolling", "analysis_curves", "analysis_fits"):
        assert key not in app.session_state or app.session_state[key] is None
    assert app.session_state["df_raw_od_data"] is None
    assert app.session_state["batch_min_fold"] == 1.3

    app.switch_page("1_growth_analysis.py").run()
    assert not app.exception
    assert any("upload data first" in w.value for w in app.warning)

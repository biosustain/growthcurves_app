from pathlib import Path

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

REPO = Path(__file__).resolve().parents[2]


def _logistic(t, k=1.0, r=0.8, n0=0.02, t0=0.0):
    return k / (1 + (k / n0 - 1) * np.exp(-r * (t - t0)))


def _data(reactors):
    t = np.linspace(0, 20, 120)
    return pd.DataFrame(
        {r: _logistic(t, r=0.5 + 0.1 * i) for i, r in enumerate(reactors)}, index=t
    )


def _analysed_app(monkeypatch):
    monkeypatch.chdir(REPO)
    app = AppTest.from_file(
        str(REPO / "AutoGrowth/1_growth_analysis.py"), default_timeout=60
    )
    app.session_state["df_rolling"] = _data(["r1", "r2"])
    app.run()
    assert not app.exception
    next(b for b in app.button if b.label == "Run Analysis").click().run()
    assert not app.exception
    reactors = {c["reactor"] for c in app.session_state["analysis_curves"].values()}
    assert reactors == {"r1", "r2"}
    return app


def test_excluded_reactor_is_dropped_from_stored_analysis(monkeypatch):
    app = _analysed_app(monkeypatch)
    app.session_state["analysis_curve"] = next(
        k
        for k, c in app.session_state["analysis_curves"].items()
        if c["reactor"] == "r2"
    )
    app.session_state["df_rolling"] = _data(["r1"])
    app.run()
    assert not app.exception
    curves = app.session_state["analysis_curves"]
    assert {c["reactor"] for c in curves.values()} == {"r1"}
    assert app.session_state["analysis_curve"] in curves
    assert any("r2" in w.value for w in app.warning)


def test_replacement_dataset_clears_stored_analysis(monkeypatch):
    app = _analysed_app(monkeypatch)
    app.session_state["df_rolling"] = _data(["a", "b"])
    app.run()
    assert not app.exception
    assert "analysis_curves" not in app.session_state
    assert any("run the analysis again" in i.value for i in app.info)


def test_comparative_plots_drop_stale_curves(monkeypatch):
    app = _analysed_app(monkeypatch)
    plots = AppTest.from_file(
        str(REPO / "AutoGrowth/3_comparative_plots.py"), default_timeout=60
    )
    for k in ("analysis_curves", "analysis_fits", "analysis_options"):
        plots.session_state[k] = app.session_state[k]
    plots.session_state["analysis_dilutions"] = None
    plots.session_state["df_rolling"] = _data(["r1"])
    plots.run()
    assert not plots.exception
    curves = plots.session_state["analysis_curves"]
    assert {c["reactor"] for c in curves.values()} == {"r1"}
    assert any("r2" in w.value for w in plots.warning)


def test_widened_time_window_is_reported_until_rerun(monkeypatch):
    app = _analysed_app(monkeypatch)
    full = app.session_state["df_rolling"]
    app.session_state["df_rolling"] = full.loc[6.0:]  # global window trimmed
    app.run()
    assert not app.exception
    assert not any("widened" in w.value for w in app.warning)

    app.session_state["df_rolling"] = full  # widened again
    app.run()
    assert not app.exception
    assert any("widened" in w.value and "r1" in w.value for w in app.warning)
    app.run()  # still reported
    assert any("widened" in w.value for w in app.warning)

    next(b for b in app.button if b.label == "Run Analysis").click().run()
    assert not app.exception
    assert not any("widened" in w.value for w in app.warning)


def test_reactor_included_again_is_reported(monkeypatch):
    app = _analysed_app(monkeypatch)
    full = app.session_state["df_rolling"]
    app.session_state["df_rolling"] = full[["r1"]]
    app.run()
    app.session_state["df_rolling"] = full
    app.run()
    assert not app.exception
    assert any("Reactors not in the last analysis: r2" in w.value for w in app.warning)


def test_changed_dilution_events_file_clears_stored_analysis(monkeypatch):
    app = _analysed_app(monkeypatch)
    app.session_state["analysis_events_key"] = "key of the old file"
    app.session_state["turbidostat_meta_upload_bytes"] = None  # restored session
    app.run()
    assert "analysis_curves" in app.session_state

    app.session_state["turbidostat_meta_upload_bytes"] = b"timestamp,unit\n"
    app.run()
    assert not app.exception
    assert "analysis_curves" not in app.session_state
    assert any("dilution events file changed" in i.value for i in app.info)


def _sawtooth(shift=0.0):
    t = np.arange(0, 12, 2 / 60)
    return pd.DataFrame(
        {r: 0.3 * np.exp(mu * np.mod(t + shift, 2.0)) for r, mu in [("r1", 0.35)]},
        index=t,
    )


def test_other_detected_dilutions_clear_the_stored_analysis(monkeypatch):
    monkeypatch.chdir(REPO)
    app = AppTest.from_file(
        str(REPO / "AutoGrowth/1_growth_analysis.py"), default_timeout=60
    )
    app.session_state["df_rolling"] = _sawtooth()
    app.run()
    app.pills(key="analysis_dilution_mode").set_value("auto").run()
    next(b for b in app.button if b.label == "Run Analysis").click().run()
    assert len(app.session_state["analysis_curves"]) > 3

    # trimmed: refitted within the same windows
    app.session_state["df_rolling"] = _sawtooth().loc[3.0:]
    app.run()
    assert not app.exception
    assert any("Refitted" in w.value for w in app.warning)
    assert app.session_state["analysis_curves"]

    # same reactor and times, dilutions 0.7 h earlier
    app.session_state["df_rolling"] = _sawtooth(shift=0.7).loc[3.0:]
    app.run()
    assert not app.exception
    assert "analysis_curves" not in app.session_state
    assert any("dilutions detected" in i.value for i in app.info)


def test_dilution_columns_are_kept_between_pages(monkeypatch):
    """Their widgets are on the Upload Data page only: neither a custom column nor
    the fingerprint of the events file may change on the other pages."""
    monkeypatch.chdir(REPO)
    monkeypatch.syspath_prepend(str(REPO / "AutoGrowth"))
    import ui_components

    def key(state):
        monkeypatch.setattr(ui_components.st, "session_state", state)
        try:
            return ui_components.events_key()
        finally:
            monkeypatch.undo()

    data = {"turbidostat_meta_upload_bytes": b"x"}
    defaults = {**data, **ui_components.DILUTION_COLUMNS}
    assert key(dict(data)) == key(defaults)
    assert key({**defaults, "turbidostat_reactor_col": "unit"}) != key(defaults)

    monkeypatch.chdir(REPO)
    app = AppTest.from_file(str(REPO / "AutoGrowth/app.py"), default_timeout=60)
    app.run()
    app.text_input(key="turbidostat_reactor_col").set_value("unit").run()
    app.switch_page("1_growth_analysis.py").run()
    assert app.session_state["turbidostat_reactor_col"] == "unit"
    app.switch_page("0_upload_data.py").run()
    assert not app.exception
    assert app.text_input(key="turbidostat_reactor_col").value == "unit"

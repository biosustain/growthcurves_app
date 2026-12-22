"""Settings presets: the processing and analysis settings without any data.

A preset is a small JSON file, so a group can share one set of settings
(feedback N) and load it before uploading new data. It holds the widget values
of the Upload Data page (``opt_*``) and the Growth Analysis page (``batch_*``
and the dilution settings), and the per-mode analysis defaults.

Loading a preset in the app starts a fresh session: the data, results and
other state are cleared, then the settings are written into session state
before the widgets run (from a button callback), like a restored session. The
whole file is read and checked first: settings whose value a widget would not
accept are left out with a warning, and a file without any usable setting
leaves the session unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, MutableMapping
from typing import Any

import streamlit as st

from growthcurve_app.session_state import _from_json_value, _to_json_serializable

FORMAT = "autogrowth-settings"
VERSION = 1
PREFIXES = ("opt_", "batch_")
# widget keys with a prefix that are not settings: the experiment ID belongs to
# one dataset (and its download file names), not to a shared preset
EXCLUDED = frozenset({"opt_custom_id"})
KEYS = frozenset(
    {
        # Upload Data page, mirrors of its widgets (defaults of the opt_* keys)
        "negative_handling",
        "remove_negative",
        "fill_na",
        "remove_max",
        "quantile_max",
        "outlier_method",
        "iqr_range_value",
        "rolling_window_iqr",
        "ecod_factor",
        "round_time",
        "aggregate_duplicated_rounded_timepoint",
        "aggregate_duplicated_rounded_timepoint_method",
        "aggregate_high_frequency_raw_data",
        "od_adjustment_window",
        # Upload Data page, columns of the dilution events file
        "turbidostat_timestamp_col",
        "turbidostat_reactor_col",
        "turbidostat_message_col",
        # Growth Analysis page
        "analysis_dilution_mode",
        "analysis_detection_k",
        "analysis_skip_first",
        "analysis_skip_last",
        "analysis_drop_margin",
        "analysis_saved_options",
        "analysis_derivative_window_h",
        "analysis_mu_method",
    }
)


def is_setting(key: str) -> bool:
    return key not in EXCLUDED and (key in KEYS or str(key).startswith(PREFIXES))


# --- values the widgets accept --------------------------------------------------
# A wrong value (e.g. text for a number input) makes the widget fail on the next
# render, after a fresh load has already cleared the session. Each check returns
# the value as the widget expects it (e.g. float for a float input) or raises
# ValueError.
def _bool(v):
    if not isinstance(v, bool):
        raise ValueError("expected true or false")
    return v


def _number(lo=None, hi=None, integer=False):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("expected a number")
        if integer:
            if not float(v).is_integer():
                raise ValueError("expected a whole number")
            v = int(v)
        else:
            v = float(v)
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            raise ValueError(f"expected a number in [{lo}, {hi}]")
        return v

    return check


def _choice(*options, optional=False):
    def check(v):
        if v is None and optional:
            return v
        if v not in options:
            raise ValueError(f"expected one of {', '.join(map(repr, options))}")
        return v

    return check


def _text(optional=False):
    def check(v):
        if v is None and optional:
            return v
        if not isinstance(v, str):
            raise ValueError("expected text")
        return v

    return check


def _scalar(v):
    """Settings without a known contract: a single JSON value only."""
    if v is not None and not isinstance(v, (bool, int, float, str)):
        raise ValueError("expected a single value")
    return v


def _saved_options(v):
    """``analysis_saved_options``: analysis options per mode."""
    if not isinstance(v, dict) or not all(
        mode in ("batch", "dilutions") and isinstance(opts, dict)
        for mode, opts in v.items()
    ):
        raise ValueError("expected options per mode (batch, dilutions)")
    return {
        mode: {str(k): check(str(k), x) for k, x in opts.items()}
        for mode, opts in v.items()
    }


# Upload Data page settings, by the name of the mirror key (opt_<name> is the
# widget key), and Growth Analysis page settings, by widget key
CONTRACTS = {
    "reactor_type": _choice("PioReactor", "Chi.Bio"),
    "negative_handling": _choice(
        "Set negative OD readings to missing (NaN)",
        "Impute negative values by moving average",
        optional=True,
    ),
    "remove_negative": _bool,
    "fill_na": _bool,
    "remove_max": _bool,
    "quantile_max": _number(0.9, 1.0),
    "outlier_method": _choice("None", "IQR", "ECOD"),
    "iqr_range_value": _number(1.0, 5.0),
    "rolling_window_iqr": _number(11, 141, integer=True),
    "ecod_factor": _number(0.5, 12.0),
    "exact_timestamps": _bool,
    "round_time": _number(5, 300, integer=True),
    "aggregate_duplicated_rounded_timepoint": _bool,
    "aggregate_duplicated_rounded_timepoint_method": _choice("median", "mean"),
    "aggregate_high_frequency_raw_data": _bool,
    "od_adjustment_window": _number(1, integer=True),
    "turbidostat_timestamp_col": _choice("timestamp", "timestamp_localtime"),
    "turbidostat_reactor_col": _text(),
    "turbidostat_message_col": _text(),
    "batch_model_family": _choice(
        "Mechanistic parametric", "Phenomenological parametric", "Non-parametric"
    ),
    "batch_growth_method": _text(),
    "batch_window_points": _number(3, 200, integer=True),
    "batch_min_window_hours": _number(0.0),
    "batch_spline_mode": _choice("auto", "manual"),
    "batch_spline_smooth": _number(0.0),
    "batch_min_data_points": _number(1, 100, integer=True),
    "batch_min_signal_to_noise": _number(0.1, 100.0),
    "batch_min_od_increase": _number(0.0),
    "batch_min_growth_rate": _number(0.0),
    "batch_min_fold": _number(1.0),
    "analysis_dilution_mode": _choice("none", "events", "auto", optional=True),
    "analysis_detection_k": _number(1.0),
    "analysis_skip_first": _bool,
    "analysis_skip_last": _bool,
    "analysis_drop_margin": _number(0, 50, integer=True),
    "analysis_derivative_window_h": _number(0.05),
    "analysis_mu_method": _text(),
    "analysis_saved_options": _saved_options,
}


def check(key: str, value: Any) -> Any:
    """``value`` as the widget of setting ``key`` accepts it; ValueError if not."""
    name = key
    if name.startswith("opt_"):
        name = name[len("opt_") :]
        if name.endswith("_pill"):  # toggle button: its label when on, else None
            return _text(optional=True)(value)
    return CONTRACTS.get(name, _scalar)(value)


def keep_settings(state: MutableMapping) -> None:
    """Keep the settings in state between pages. Run on every page (from the
    entry point): a value written by the app survives while its widget is not
    rendered, a widget's own value does not."""
    for key in [k for k in state.keys() if is_setting(k)]:
        state[key] = state[key]


def collect(state: Mapping) -> dict[str, Any]:
    """The settings in state, as JSON-serialisable values."""
    out = {}
    for key in sorted(map(str, state.keys())):
        if not is_setting(key):
            continue
        try:
            out[key] = _to_json_serializable(state[key])
        except TypeError:
            continue
    return out


def to_json(state: Mapping) -> str:
    return json.dumps(
        {"format": FORMAT, "version": VERSION, "settings": collect(state)}, indent=2
    )


def load(
    state: MutableMapping, text: str | bytes, fresh: bool = False
) -> tuple[list[str], list[str]]:
    """Write the settings of a preset into state. Returns (keys set, warnings).

    The whole file is read and checked before state is changed: keys that are
    not settings are ignored, settings whose value the widget would not accept
    are left out, each with a warning. With ``fresh``, state is cleared first
    (data, results and all other state), but only when the file holds at least
    one usable setting: otherwise state is left unchanged."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return [], [f"Not a settings file: {e}"]
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return [], ["Not an AutoGrowth settings file."]
    settings = data.get("settings")
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        return [], ["Not an AutoGrowth settings file: its settings are not a mapping."]
    values, warnings = {}, []
    ignored = sorted(str(k) for k in settings if not is_setting(str(k)))
    if ignored:
        warnings.append(f"Ignored unknown keys: {', '.join(ignored)}")
    for key, value in settings.items():
        key = str(key)
        if not is_setting(key):
            continue
        try:
            values[key] = check(key, _from_json_value(value))
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            warnings.append(f"Ignored setting {key} = {value!r}: {e}")
    if not values:
        if fresh:
            warnings.append("No settings loaded: the session was left unchanged.")
        return [], warnings
    if fresh:
        state.clear()
    for key, value in values.items():  # session state has no update()
        state[key] = value
    return list(values), warnings


# --- UI ---------------------------------------------------------------------------
UPLOAD_KEY = "settings_preset_upload"


def _uploaded() -> bytes | None:
    """Content of the uploaded settings file, or None."""
    upload = st.session_state.get(UPLOAD_KEY)
    return None if upload is None else upload.getvalue()


def _on_load():
    """Start a fresh session with the settings of the uploaded file."""
    text = _uploaded()
    if text is None:
        return
    applied, warnings = load(st.session_state, text, fresh=True)
    st.session_state["settings_preset_result"] = (len(applied), warnings)


def render_settings_preset_ui(custom_id: str = "autogrowth") -> None:
    """Download the current settings, or load a settings file."""
    with st.expander("Settings preset (no data)", icon=":material/tune:"):
        st.caption(
            "Share one set of processing and analysis settings: download them as "
            "a small JSON file, and load it here to start a fresh session with "
            "them. Data and results are not included: loading settings clears "
            "the uploaded data, the analysis and all other settings."
        )
        down_col, up_col = st.columns(2, gap="large")
        down_col.download_button(
            "Download current settings",
            data=to_json(st.session_state),
            file_name=f"{custom_id}_settings.json",
            mime="application/json",
            key="download_settings_preset",
            width="stretch",
        )
        with up_col:
            st.file_uploader("Settings file", type=["json"], key=UPLOAD_KEY)
            st.button(
                "Load settings",
                type="primary",
                key="load_settings_preset",
                on_click=_on_load,
                help="Starts a fresh session: the data and results are cleared.",
                disabled=_uploaded() is None,
            )
        result = st.session_state.pop("settings_preset_result", None)
        if result is not None:
            n, warnings = result
            for warning in warnings:
                st.warning(warning)
            if n:
                st.success(f"Loaded {n} settings.")

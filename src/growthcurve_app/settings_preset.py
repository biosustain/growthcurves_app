"""Settings presets: the processing and analysis settings without any data.

A preset is a small JSON file, so a group can share one set of settings
(feedback N) and load it before uploading new data. It holds the widget values
of the Upload Data page (``opt_*``) and the Growth Analysis page (``batch_*``
and the dilution settings), and the per-mode analysis defaults.

Loading a preset in the app starts a fresh session: the data, results and
other state are cleared, then the settings are written into session state
before the widgets run (from a button callback), like a restored session.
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
    return key in KEYS or str(key).startswith(PREFIXES)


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
    """Write the settings of a preset into state. Returns (keys set, warnings);
    keys that are not settings are ignored. With ``fresh``, state is cleared
    first (data, results and all other state), but only for a valid settings
    file: a file that cannot be read leaves state unchanged."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return [], [f"Not a settings file: {e}"]
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return [], ["Not an AutoGrowth settings file."]
    settings = data.get("settings") or {}
    if fresh:
        state.clear()
    ignored = sorted(k for k in settings if not is_setting(k))
    applied = []
    for key, value in settings.items():
        if is_setting(key):
            state[key] = _from_json_value(value)
            applied.append(key)
    warnings = [f"Ignored unknown keys: {', '.join(ignored)}"] if ignored else []
    return applied, warnings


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

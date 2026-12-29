import hashlib

import streamlit as st

from growthcurve_app import pipeline

ANALYSIS_KEYS = (
    "analysis_curves",
    "analysis_fits",
    "analysis_curve",
    "analysis_inputs",
    "analysis_events_key",
    "analysis_detected",
)
# Columns of the dilution events file: widget key on the Upload Data page and default
DILUTION_COLUMNS = {
    "turbidostat_timestamp_col": "timestamp_localtime",
    "turbidostat_reactor_col": "pioreactor_unit",
    "turbidostat_message_col": "message",
}


def dilution_column(key: str) -> str:
    """Column chosen for the dilution events file, or its default."""
    return st.session_state.get(key, DILUTION_COLUMNS[key])


def page_header_with_help(title: str, help_text: str):
    """Render a standard title row with a right-aligned help popover."""
    title_col, popover_col = st.columns([9, 2])
    with title_col:
        st.title(title)
    with popover_col:
        st.write("")
        with st.popover("Help", width="stretch"):
            st.markdown(help_text)
    st.divider()


def show_warning_to_upload_data():
    """Show a warning message to upload data."""
    with st.container(border=True, key="card_upload_warning"):
        col1, col2 = st.columns([4, 1], vertical_alignment="bottom")
        with col1:
            st.warning("No data available for analysis. Please upload data first.")
        with col2:
            st.page_link(
                "0_upload_data.py",
                icon=":material/upload:",
                label="Upload Data",
                help="Go to upload data page.",
            )


def render_markdown(fpath: str):
    """Open and write markdown content from file."""
    with open(fpath, "r", encoding="utf-8") as f:
        about_content = f.read()
    st.write(about_content)


def events_key() -> str | None:
    """Fingerprint of the dilution events file and how it is read, or None when
    no file is uploaded. Stored with an analysis run on the events file."""
    ss = st.session_state
    data = ss.get("turbidostat_meta_upload_bytes")
    if data is None:
        return None
    h = hashlib.sha1(bytes(data))
    h.update(repr(ss.get("start_time")).encode())
    for k in ("turbidostat_timestamp_col", "turbidostat_reactor_col"):  # as read
        h.update(repr(dilution_column(k)).encode())
    return h.hexdigest()


def store_run_inputs(df, dilution_mode: str, detected: dict | None = None):
    """Remember what a new analysis was run on, for ``drop_stale_analysis``.
    ``detected``: the drops found in automatic mode, before the margin and any
    edits of the windows."""
    ss = st.session_state
    ss["analysis_inputs"] = pipeline.run_inputs(df)
    ss["analysis_events_key"] = events_key() if dilution_mode == "events" else None
    ss["analysis_detected"] = (
        {"k": float(ss["analysis_detection_k"]), "drops": detected}
        if dilution_mode == "auto"
        else None
    )


def _clear_analysis(reason: str):
    ss = st.session_state
    for k in ANALYSIS_KEYS:
        ss.pop(k, None)
    st.info(f"{reason}: run the analysis again.")


def drop_stale_analysis():
    """Bring the stored analysis in line with the current data.

    The data can change after an analysis on the Upload Data page (reactors
    excluded or included, time windows trimmed or widened, processing options
    changed, another file or dilution events file uploaded).

    - Another dilution events file (for an analysis run on one): the stored
      analysis is cleared, as its windows came from the old file.
    - Other dilutions detected in the changed readings of a reactor (for an
      analysis run with automatic detection): the stored analysis is cleared, as
      its windows would run across the new dilutions.
    - Curves the data no longer covers are removed with their fits; curves
      whose readings changed are refitted with their own settings, which resets
      their lasso selection and manual edits. Both are reported and the curve
      review widgets are reset. If no curve is left, the stored analysis is
      cleared so it is run again.
    - Reads the analysis does not cover (reactors included again, a widened
      time window) are reported until the analysis is run again.
    """
    ss = st.session_state
    df, curves = ss.get("df_rolling"), ss.get("analysis_curves")
    if df is None or not curves:
        return
    stored, current = ss.get("analysis_events_key"), events_key()
    # a restored session has no events file bytes: nothing to compare
    if stored is not None and current is not None and stored != current:
        _clear_analysis("The dilution events file changed since the last analysis")
        return
    _refresh_curves(df, curves)
    if ss.get("analysis_curves"):
        _report_uncovered_reads(df)


def _report_uncovered_reads(df):
    """Warn about reads the analysis has no curves for. Sessions saved before
    the covered reads were stored take the current reads as covered."""
    ss = st.session_state
    covered = ss.get("analysis_inputs")
    if covered is None:
        ss["analysis_inputs"] = pipeline.run_inputs(df)
        return
    added, widened, ss["analysis_inputs"] = pipeline.input_changes(covered, df)
    if added:
        st.warning(
            "Reactors not in the last analysis: "
            f"{', '.join(sorted(added))}. Run the analysis again to include them."
        )
    if widened:
        st.warning(
            "Reads outside the analysed windows (time window widened): "
            f"{', '.join(sorted(widened))}. Run the analysis again to include them."
        )


def _refresh_curves(df, curves):
    """Remove the curves df no longer covers and refit those whose reads
    changed (see ``drop_stale_analysis``)."""
    ss = st.session_state
    stale = pipeline.stale_curves(df, curves)
    changed = pipeline.changed_curves(df, curves)
    if len(stale) == len(curves):
        _clear_analysis("The uploaded data changed since the last analysis")
        return
    if not stale and not changed and all("signature" in c for c in curves.values()):
        return

    detected = ss.get("analysis_detected")
    if changed and detected:
        moved = pipeline.moved_dilutions(
            df,
            sorted({curves[k]["reactor"] for k in changed}),
            detected["drops"],
            k=detected["k"],
            covered=ss.get("analysis_inputs"),
        )
        if moved:
            _clear_analysis(
                "The dilutions detected in the data changed since the last analysis "
                f"({', '.join(moved)})"
            )
            return

    def reactors(ids):
        return ", ".join(sorted({str(curves[k]["reactor"]) for k in ids}))

    removed, refitted = reactors(stale), reactors(changed)
    with st.spinner("Refitting curves whose readings changed...", show_time=True):
        # also stores signatures for curves of sessions saved before them
        ss["analysis_curves"], ss["analysis_fits"], _, _ = pipeline.refresh(
            df, curves, ss.get("analysis_fits") or {}, ss["analysis_options"]
        )
    # curves trimmed at the edges of the run get new ids (order kept): keep the
    # selected curve selected
    kept = [k for k in curves if k not in stale]
    renamed = dict(zip(kept, ss["analysis_curves"], strict=True))
    if ss.get("analysis_curve") in renamed:
        ss["analysis_curve"] = renamed[ss["analysis_curve"]]
    if not stale and not changed:
        return
    for k in [k for k in ss if str(k).startswith("an_")]:  # curve review widgets
        del ss[k]
    if ss.get("analysis_curve") not in ss["analysis_curves"]:
        ss["analysis_curve"] = next(iter(ss["analysis_curves"]))
    if stale:
        st.warning(
            f"Removed curves no longer in the uploaded data: {removed}. "
            "Run the analysis again to include changes to the data."
        )
    if changed:
        st.warning(
            f"Refitted curves whose readings changed since the analysis: {refitted}. "
            "Their lasso selections and manual edits were reset."
        )

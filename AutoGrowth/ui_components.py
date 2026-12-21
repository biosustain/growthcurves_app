import streamlit as st

from growthcurve_app import pipeline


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


def drop_stale_analysis():
    """Bring the stored analysis in line with the current data.

    The data can change after an analysis on the Upload Data page (reactors
    excluded, time windows trimmed, processing options changed, another file
    uploaded). Curves the data no longer covers are removed with their fits;
    curves whose readings changed are refitted with their own settings, which
    resets their lasso selection and manual edits. Both are reported and the
    curve review widgets are reset. If no curve is left, the stored analysis is
    cleared so it is run again.
    """
    ss = st.session_state
    df, curves = ss.get("df_rolling"), ss.get("analysis_curves")
    if df is None or not curves:
        return
    stale = pipeline.stale_curves(df, curves)
    changed = pipeline.changed_curves(df, curves)
    if len(stale) == len(curves):
        for k in ("analysis_curves", "analysis_fits", "analysis_curve"):
            ss.pop(k, None)
        st.info(
            "The uploaded data changed since the last analysis: run the analysis "
            "again."
        )
        return
    if not stale and not changed and all("signature" in c for c in curves.values()):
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

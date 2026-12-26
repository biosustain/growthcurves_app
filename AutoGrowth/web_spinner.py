"""Show spinners in the browser version of the app (stlite), used by app.py.

Python runs on a single thread there: while it computes, no message reaches the page.
A spinner would thus only be sent when the computation is over, and never show.
"""

import time
from contextlib import contextmanager

import streamlit as st
from pyodide.ffi import can_run_sync  # only exists in the browser
from streamlit.elements import spinner as streamlit_spinner

PAUSE = 0.1  # seconds, to send the spinner


def patch_spinner() -> None:
    """Make `st.spinner` pause until the spinner is sent, before the computation.

    Other tasks can only run during the pause if the browser is able to suspend
    WebAssembly (JSPI, e.g. Chrome and Edge from version 137). In other browsers the
    app works the same, but without spinners.
    """
    if getattr(st.spinner, "_pauses", False):
        return
    original = st.spinner
    # Streamlit waits 0.5 s to leave out spinners of short computations.
    streamlit_spinner.DELAY_SECS = 0

    @contextmanager
    def spinner(*args, **kwargs):
        with original(*args, **kwargs):
            if can_run_sync():
                time.sleep(PAUSE)
            yield

    spinner._pauses = True
    st.spinner = spinner

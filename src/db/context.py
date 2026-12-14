"""Who is signed in right now.

In the app the answer comes from Streamlit's session state (one value per browser tab, so two people
using two tabs never mix up). Outside Streamlit (tests, scripts) set it with use_user().
"""
import contextvars
from contextlib import contextmanager

_override: contextvars.ContextVar = contextvars.ContextVar("smart_insights_user_id", default=None)


class NotSignedIn(PermissionError):
    """Raised when data is requested but nobody is signed in."""


def get_current_user_id() -> int | None:
    try:
        import streamlit as st

        value = st.session_state.get("user_id")
        if value is not None:
            return int(value)
    except Exception:
        pass
    return _override.get()


@contextmanager
def use_user(user_id: int | None):
    """Pretend user_id is signed in for the duration of the block (tests and scripts)."""
    token = _override.set(user_id)
    try:
        yield
    finally:
        _override.reset(token)

"""The small PIN box shown before anything is deleted."""
import streamlit as st

from src.db.auth import PIN_MAX


def ask_pin(form_key: str, button_label: str, *, prompt: str = "Enter your PIN to confirm", icon: str | None = None):
    """Draw a one-field PIN form. Returns the typed PIN when the button was pressed, otherwise None.

    The caller passes that PIN to the repository function, which checks it. The field is cleared
    after every press, so the PIN is never left on screen.
    """
    with st.form(form_key, clear_on_submit=True, border=False):
        pin = st.text_input(prompt, type="password", max_chars=PIN_MAX, key=f"{form_key}_pin")
        pressed = st.form_submit_button(button_label, type="primary", icon=icon)
    return pin if pressed else None

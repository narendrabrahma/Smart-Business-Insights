"""Sign-in, registration, and one-time recovery code display."""
from datetime import datetime

import streamlit as st

from src.db.auth import (
    PIN_MAX,
    PIN_MIN,
    AccountError,
    AuthError,
    create_account,
    list_accounts,
    login_by_username,
    reset_pin_by_username,
    validate_pin,
    validate_username,
)
from src.ui.components import brand_mark_svg, keyed_container


def _start_session(user: dict, recovery_code: str | None = None):
    """Mark the account as signed in and open Workspace & data."""
    st.session_state.clear()
    st.session_state["user_id"] = user["user_id"]
    st.session_state["username"] = user["username"]
    st.session_state["nav_page"] = "Workspace"
    if recovery_code:
        st.session_state["pending_recovery"] = recovery_code
    st.rerun()


def _pin_pair(prefix: str, label: str = "PIN"):
    first = st.text_input(
        f"{label} ({PIN_MIN}–{PIN_MAX} digits)",
        type="password",
        max_chars=PIN_MAX,
        placeholder="Numeric digits only",
        key=f"{prefix}_pin",
    )
    again = st.text_input(
        f"Confirm {label}",
        type="password",
        max_chars=PIN_MAX,
        placeholder="Re-enter the same PIN",
        key=f"{prefix}_pin2",
    )
    return first, again


def _check_pair(first: str, again: str):
    if first != again:
        raise AccountError("The two PIN entries do not match.")


def _sign_in_view():
    with st.form("signin_form", border=False):
        username = st.text_input(
            "Username",
            placeholder="Enter your username",
            max_chars=32,
            key="signin_username",
        )
        pin = st.text_input(
            "PIN",
            type="password",
            max_chars=PIN_MAX,
            placeholder=f"{PIN_MIN}–{PIN_MAX} digit PIN",
            key="signin_pin",
        )
        pressed = st.form_submit_button(
            "Sign in to Workspace",
            type="primary",
            icon=":material/login:",
            width="stretch",
        )
    if pressed:
        try:
            with st.spinner("Signing in to your workspace..."):
                user = login_by_username(username, pin)
            _start_session(user)
        except AuthError as exc:
            st.error(str(exc), icon=":material/error:")

    with st.container(horizontal=True, horizontal_alignment="center"):
        if st.button(
            "Forgot password?",
            key="forgot_password_btn",
            type="tertiary",
            icon=":material/lock_reset:",
            width="content",
        ):
            st.session_state["auth_forgot_password"] = True
            typed = (st.session_state.get("signin_username") or "").strip()
            if typed and not st.session_state.get("recover_username"):
                st.session_state["recover_username"] = typed
            st.rerun()


def _create_view(first_account: bool):
    if first_account:
        st.info(
            "Create your local owner account to set up your store workspace.",
            icon=":material/info:",
        )
    with st.form("create_form", border=False):
        c1, c2 = st.columns(2, gap="small")
        with c1:
            name = st.text_input(
                "Username",
                placeholder="e.g. Naren",
                max_chars=32,
                help="2–32 characters: letters, numbers, spaces, dots, dashes or underscores.",
                key="create_name",
            )
        with c2:
            business = st.text_input(
                "Store / business name",
                placeholder="e.g. Naren Stores",
                max_chars=100,
                key="create_biz",
            )

        pin, again = _pin_pair("create")
        pressed = st.form_submit_button(
            "Create account",
            type="primary",
            icon=":material/person_add:",
            width="stretch",
        )
    if pressed:
        try:
            validate_username(name)
            validate_pin(pin)
            _check_pair(pin, again)
            with st.spinner("Creating your workspace account..."):
                user, code = create_account(
                    name,
                    pin,
                    business_name=business,
                )
            st.session_state["created_recovery_code"] = code
            st.session_state["created_recovery_user"] = user["username"]
            for k in ("create_name", "create_biz", "create_pin", "create_pin2"):
                st.session_state.pop(k, None)
            st.rerun()
        except AuthError as exc:
            st.error(str(exc), icon=":material/error:")


def _clear_forgot_state():
    for key in (
        "auth_forgot_password",
        "recover_done_code",
        "recover_done_user",
        "recover_username",
        "recover_code",
        "recover_pin",
        "recover_pin2",
    ):
        st.session_state.pop(key, None)


def _forgot_password_view():
    done_code = st.session_state.get("recover_done_code")
    done_user = st.session_state.get("recover_done_user", "Owner")

    if done_code:
        st.subheader("PIN reset complete", anchor=False)
        st.success(
            f"Your PIN for **{done_user}** has been updated. Use your new PIN to sign in.",
            icon=":material/check_circle:",
        )
        st.caption("Save your new one-time recovery code below. Your previous recovery code is no longer valid.")
        st.code(done_code, language=None)
        backup_txt = (
            f"Smart Business Insights — New Recovery Code\n"
            f"Account: {done_user}\n"
            f"Generated: {datetime.now():%Y-%m-%d %H:%M}\n"
            f"Recovery Code: {done_code}\n"
        ).encode("utf-8")
        st.download_button(
            "Download new recovery code (.txt)",
            backup_txt,
            file_name=f"smart_business_insights_recovery_{done_user.lower().replace(' ', '_')}.txt",
            mime="text/plain",
            icon=":material/download:",
            width="stretch",
            key="dl_new_recovery_txt",
        )
        if st.button(
            "Return to Sign in",
            type="primary",
            icon=":material/login:",
            width="stretch",
            key="recover_return_login",
        ):
            _clear_forgot_state()
            st.session_state["signin_username"] = done_user
            st.session_state["auth_mode"] = "Sign in"
            st.rerun()
        return

    st.subheader("Forgot password / reset PIN", anchor=False)
    st.caption(
        "Enter your username and the 12-character recovery code saved at sign-up to set a new PIN."
    )
    with st.form("forgot_password_form", border=False):
        username = st.text_input(
            "Username",
            placeholder="Enter your username",
            max_chars=32,
            key="recover_username",
        )
        recovery_code = st.text_input(
            "Recovery code",
            placeholder="e.g. ABCD-EFGH-JKLM",
            max_chars=24,
            key="recover_code",
        )
        new_pin, confirm_pin = _pin_pair("recover", label="New PIN")
        submitted = st.form_submit_button(
            "Reset PIN",
            type="primary",
            icon=":material/lock_reset:",
            width="stretch",
        )

    if submitted:
        try:
            if not (username or "").strip():
                raise AccountError("Enter your username.")
            validate_pin(new_pin)
            _check_pair(new_pin, confirm_pin)
            with st.spinner("Updating your PIN..."):
                user, new_code = reset_pin_by_username(username, recovery_code, new_pin)
            for key in ("recover_code", "recover_pin", "recover_pin2"):
                st.session_state.pop(key, None)
            st.session_state["recover_done_user"] = user["username"]
            st.session_state["recover_done_code"] = new_code
            st.rerun()
        except AuthError as exc:
            st.error(str(exc), icon=":material/error:")

    if st.button(
        "Back to Sign in",
        key="forgot_back_btn",
        icon=":material/arrow_back:",
        width="stretch",
    ):
        _clear_forgot_state()
        st.session_state["auth_mode"] = "Sign in"
        st.rerun()


def _render_created_recovery_card(code: str, username: str):
    """Display one-time recovery code after signup, then route cleanly to Sign in (login) page."""
    st.success(
        f"Account **{username}** created! Save your recovery code below, then sign in with your PIN.",
        icon=":material/check_circle:",
    )
    st.code(code, language=None)
    backup_txt = (
        f"Smart Business Insights — Recovery Code\n"
        f"Account: {username}\n"
        f"Generated: {datetime.now():%Y-%m-%d %H:%M}\n"
        f"Recovery Code: {code}\n"
    ).encode("utf-8")
    st.download_button(
        "Download recovery code (.txt)",
        backup_txt,
        file_name=f"smart_business_insights_recovery_{username.lower().replace(' ', '_')}.txt",
        mime="text/plain",
        icon=":material/download:",
        width="stretch",
        key="dl_signup_recovery_txt",
    )
    saved = st.checkbox("I have saved my recovery code", key="signup_recovery_saved")
    if st.button(
        "Go to Sign in",
        type="primary",
        icon=":material/login:",
        disabled=not saved,
        width="stretch",
        key="signup_go_signin",
    ):
        st.session_state.pop("created_recovery_code", None)
        st.session_state.pop("created_recovery_user", None)
        st.session_state.pop("signup_recovery_saved", None)
        st.session_state["signin_username"] = username
        st.session_state["auth_mode"] = "Sign in"
        st.rerun()


def show_auth_page():
    accounts = list_accounts()
    _, center, _ = st.columns([1, 1.45, 1])
    with center:
        st.markdown(
            '<div class="auth-head">'
            f'<div class="auth-logo-wrap">{brand_mark_svg(30)}<h1>Smart Business Insights</h1></div>'
            '<p>Sign in to access your local store workspace, datasets, and analytics.</p>'
            '</div>',
            unsafe_allow_html=True,
        )
        with keyed_container("auth_card"):
            created_code = st.session_state.get("created_recovery_code")
            if created_code:
                _render_created_recovery_card(
                    created_code,
                    st.session_state.get("created_recovery_user", "Owner"),
                )
            elif accounts and st.session_state.get("auth_forgot_password"):
                _forgot_password_view()
            elif accounts:
                if st.session_state.get("auth_mode") not in ("Sign in", "Create account"):
                    st.session_state["auth_mode"] = "Sign in"
                mode = st.segmented_control(
                    "Account action",
                    ["Sign in", "Create account"],
                    key="auth_mode",
                    label_visibility="collapsed",
                    width="stretch",
                )
                if mode == "Create account":
                    _create_view(first_account=False)
                else:
                    _sign_in_view()
            else:
                st.subheader("Create your owner account", anchor=False)
                _create_view(first_account=True)


def show_recovery_screen():
    """Shown once after creating an account."""
    code = st.session_state.get("pending_recovery", "")
    username = st.session_state.get("username", "Owner")
    _, middle, _ = st.columns([1, 1.4, 1])
    with middle:
        st.space("small")
        with keyed_container("auth_card"):
            st.subheader("Save your recovery code", anchor=False)
            st.caption(
                "This one-time code is shown once after creating your account. "
                "Store it safely offline."
            )
            st.code(code, language=None)
            backup_txt = (
                f"Smart Business Insights — Recovery Code\n"
                f"Account: {username}\n"
                f"Generated: {datetime.now():%Y-%m-%d %H:%M}\n"
                f"Recovery Code: {code}\n"
            ).encode("utf-8")
            st.download_button(
                "Download recovery code (.txt)",
                backup_txt,
                file_name=f"smart_business_insights_recovery_{username.lower().replace(' ', '_')}.txt",
                mime="text/plain",
                icon=":material/download:",
                width="stretch",
                key="dl_recovery_txt",
            )
            st.warning(
                "Store this code somewhere private and safe before continuing.",
                icon=":material/warning:",
            )
            saved = st.checkbox("I have saved my recovery code", key="recovery_saved")
            if st.button(
                "Continue to Workspace & data",
                type="primary",
                icon=":material/arrow_forward:",
                disabled=not saved,
                width="stretch",
                key="recovery_continue",
            ):
                st.session_state.pop("pending_recovery", None)
                st.session_state["nav_page"] = "Workspace"
                st.rerun()

"""Login and student registration views."""

import re
from pathlib import Path

import httpx
import streamlit as st
from postgrest.exceptions import APIError
from supabase_auth.errors import AuthError, AuthRetryableError, AuthWeakPasswordError

from auth import AccountDisabledError, ProfileError, clear_local_session, complete_login
from database.supabase_client import read_secret


LOGO = Path(__file__).resolve().parent / "assets" / "smartattend-logo.svg"
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# Supabase projects can use email codes of 6 to 10 digits.
CODE_PATTERN = re.compile(r"[0-9]{6,10}")
MIN_PASSWORD_LENGTH = 10


def _finish_authentication(client, response):
    try:
        complete_login(client, response.session, response.user)
    except AccountDisabledError:
        st.error("This account has been disabled. Contact your institution administrator.")
        return
    except (APIError, ProfileError, httpx.HTTPError):
        st.error(
            "Could not complete sign-in because the account profile could not be loaded. "
            "Check the Supabase profile setup and try again."
        )
        return
    st.session_state.pop("pending_signup_email", None)
    st.rerun()


def _sign_in(client, email, password):
    try:
        response = client.auth.sign_in_with_password(
            {"email": email, "password": password}
        )
    except (AuthRetryableError, httpx.HTTPError):
        st.error("Could not reach Supabase. Check your connection and try again.")
        return
    except AuthError:
        st.error("Sign-in failed. Check your credentials and confirm your email address.")
        return
    _finish_authentication(client, response)


def _demo_login(role):
    """Return the public demo login for a role. It exists only on the demo site."""
    return read_secret("demo", f"{role}_email"), read_secret("demo", f"{role}_password")


def is_demo():
    return all(_demo_login("teacher"))


def _render_demo_logins(client, disabled):
    st.info("This is a demo. Every student, teacher, and attendance record is invented.")
    for column, role in zip(st.columns(2), ("teacher", "student")):
        email, password = _demo_login(role)
        if email and password and column.button(
            f"Try as {role.capitalize()}", key=f"demo_{role}", type="primary",
            disabled=disabled, width="stretch",
        ):
            _sign_in(client, email, password)
    st.caption("Please do not enter real names or other people's photos or voices.")


def _render_sign_in(client, disabled):
    st.subheader("Sign in")
    with st.form("sign_in_form"):
        email = st.text_input("Email", key="login_email", max_chars=254)
        password = st.text_input("Password", type="password", key="login_password", max_chars=128)
        submitted = st.form_submit_button(
            "Sign in", key="login_submit", type="primary", disabled=disabled, width="stretch"
        )
    if not submitted:
        return
    if not EMAIL_PATTERN.fullmatch(email.strip()) or not password:
        st.error("Enter a valid email address and password.")
        return
    _sign_in(client, email.strip(), password)


def _render_password_recovery(client, disabled):
    pending_email = st.session_state.get("pending_reset_email")
    with st.expander("Forgot password?", expanded=bool(pending_email)):
        if not pending_email:
            with st.form("password_reset_request_form"):
                email = st.text_input("Account email", key="password_reset_email", max_chars=254)
                submitted = st.form_submit_button(
                    "Send reset code", disabled=disabled, key="password_reset_request_submit"
                )
            if submitted:
                if not EMAIL_PATTERN.fullmatch(email.strip()):
                    st.error("Enter a valid email address.")
                    return
                try:
                    client.auth.reset_password_for_email(email.strip())
                except (AuthError, httpx.HTTPError):
                    st.error("Could not request a reset code. Check your connection and try again.")
                    return
                st.session_state["pending_reset_email"] = email.strip()
                st.rerun()
            return

        st.caption(f"If an account exists for {pending_email}, Supabase will email a reset code.")
        with st.form("password_reset_complete_form"):
            token = st.text_input("Recovery code", max_chars=10, key="recovery_code")
            password = st.text_input(
                "New password", type="password", max_chars=128, key="recovery_password"
            )
            confirm = st.text_input(
                "Confirm new password", type="password", max_chars=128,
                key="recovery_password_confirm",
            )
            submitted = st.form_submit_button(
                "Reset password", type="primary", disabled=disabled,
                key="password_reset_complete_submit",
            )
        if submitted:
            if not CODE_PATTERN.fullmatch(token.strip()):
                st.error("Enter the recovery code from your email (numbers only).")
                return
            if len(password) < MIN_PASSWORD_LENGTH:
                st.error(f"Choose a password with at least {MIN_PASSWORD_LENGTH} characters.")
                return
            if password != confirm:
                st.error("The passwords do not match.")
                return
            try:
                client.auth.verify_otp(
                    {"email": pending_email, "token": token.strip(), "type": "recovery"}
                )
                client.auth.update_user({"password": password})
            except (AuthRetryableError, httpx.HTTPError):
                st.error("Could not reach Supabase. Check your connection and try again.")
                return
            except AuthWeakPasswordError:
                st.error("That password is too weak. Request a new code and choose a stronger password.")
                return
            except AuthError:
                st.error("The recovery code is invalid or expired. Request a new code and try again.")
                return

            clear_local_session()
            st.session_state["password_reset_complete"] = True
            st.rerun()

        if st.button("Send another reset code", key="password_reset_resend", disabled=disabled):
            try:
                client.auth.reset_password_for_email(pending_email)
            except (AuthError, httpx.HTTPError):
                st.error("Could not request a reset code. Check your connection and try again.")
            else:
                st.success("If an account exists for this email, a new code has been requested.")


def _render_verification(client, disabled):
    email = st.session_state.get("pending_signup_email")
    if not email:
        return

    st.info("Enter the signup verification code sent to your email.")
    with st.form("verify_signup_form"):
        token = st.text_input("Email verification code", max_chars=10, key="signup_verification_code")
        submitted = st.form_submit_button(
            "Verify email", key="verify_signup_submit", type="primary", disabled=disabled
        )
    if submitted:
        if not CODE_PATTERN.fullmatch(token.strip()):
            st.error("Enter the code from your email (numbers only).")
        else:
            try:
                response = client.auth.verify_otp(
                    {"email": email, "token": token.strip(), "type": "email"}
                )
            except (AuthRetryableError, httpx.HTTPError):
                st.error("Could not reach Supabase. Check your connection and try again.")
            except AuthError:
                st.error("That verification code is invalid or expired. Request a new code and try again.")
            else:
                _finish_authentication(client, response)

    if st.button("Resend verification code", disabled=disabled):
        try:
            client.auth.resend({"type": "signup", "email": email})
        except (AuthRetryableError, httpx.HTTPError):
            st.error("Could not reach Supabase. Check your connection and try again.")
        except AuthError:
            st.error("Supabase could not resend the verification code. Please try again later.")
        else:
            st.success("A new verification code was requested.")


def _render_registration(client, disabled):
    st.subheader("Create a student account")
    st.caption("New registrations receive the Student role. Staff accounts are provisioned separately.")
    with st.form("register_form"):
        full_name = st.text_input("Full name", max_chars=100, key="register_full_name")
        email = st.text_input("Email", max_chars=254, key="register_email")
        password = st.text_input("Password", type="password", max_chars=128, key="register_password")
        confirm = st.text_input(
            "Confirm password", type="password", max_chars=128, key="register_confirm"
        )
        st.caption(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
        submitted = st.form_submit_button(
            "Create account", key="register_submit", type="primary",
            disabled=disabled, width="stretch"
        )

    if submitted:
        if not full_name.strip():
            st.error("Enter your full name.")
            return
        if not EMAIL_PATTERN.fullmatch(email.strip()):
            st.error("Enter a valid email address.")
            return
        if len(password) < MIN_PASSWORD_LENGTH:
            st.error(f"Choose a password with at least {MIN_PASSWORD_LENGTH} characters.")
            return
        if password != confirm:
            st.error("The passwords do not match.")
            return
        try:
            response = client.auth.sign_up(
                {
                    "email": email.strip(),
                    "password": password,
                    "options": {"data": {"full_name": full_name.strip()}},
                }
            )
        except (AuthRetryableError, httpx.HTTPError):
            st.error("Could not reach Supabase. Check your connection and try again.")
            return
        except AuthError:
            st.error("Could not create the account. Check the email and password requirements, then try again.")
            return

        if response.session is None:
            if response.user is None:
                st.error("Supabase did not return an account. Check project Auth settings and try again.")
                return
            st.session_state["pending_signup_email"] = email.strip()
            st.success("Account created. Verify your email to finish registration.")
            st.rerun()
        _finish_authentication(client, response)

    _render_verification(client, disabled)


def render_auth_page(client, setup_error=None):
    """Show authentication options; only student self-registration is public."""
    disabled = client is None
    notice = st.session_state.pop("auth_notice", None)
    if notice:
        st.warning(notice)
    if st.session_state.pop("password_reset_complete", False):
        st.success("Password updated. You can now sign in with your new password.")
    if setup_error:
        st.warning(setup_error)
    st.space("large")
    center = st.columns([1, 2, 1])[1]
    with center:
        st.image(str(LOGO), width=56)
        st.title("Welcome to SmartAttend AI")
        if is_demo():
            _render_demo_logins(client, disabled)
            with st.expander("Sign in with another account"):
                _render_sign_in(client, disabled)
            return
        st.caption("Sign in to your attendance workspace, or create a student account.")
        login_tab, registration_tab = st.tabs(["Sign in", "Register"])
        with login_tab:
            _render_sign_in(client, disabled)
            _render_password_recovery(client, disabled)
            st.caption(
                "Sign-in lasts for this Streamlit session. You may need to sign in "
                "again after a browser refresh or when the session ends."
            )
        with registration_tab:
            _render_registration(client, disabled)
    if disabled:
        st.caption("Authentication forms become available after Supabase is configured.")

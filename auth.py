"""Supabase authentication and profile lookup for the Streamlit app."""

from dataclasses import dataclass
from typing import Any

import httpx
import streamlit as st
from postgrest.exceptions import APIError
from supabase import Client
from supabase_auth.errors import AuthError, AuthRetryableError


VALID_ROLES = {"Admin", "Teacher", "Student"}


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: str
    email: str
    full_name: str
    role: str


class ProfileError(ValueError):
    """Raised when an authenticated account has no usable role profile."""


class AccountDisabledError(ProfileError):
    """Raised when the account profile has been disabled by an Admin."""


def _save_session(session: Any) -> None:
    st.session_state["supabase_tokens"] = {
        "access_token": session.access_token,
        "refresh_token": session.refresh_token,
    }


def clear_local_session() -> None:
    st.session_state.pop("supabase_tokens", None)
    st.session_state.pop("pending_signup_email", None)
    st.session_state.pop("pending_reset_email", None)
    st.session_state.pop("face_capture", None)
    st.session_state.pop("voice_capture", None)
    st.session_state.pop("attendance_draft", None)


def load_user_profile(client: Client, auth_user: Any) -> AuthenticatedUser:
    """Load the server-owned role from the caller's row-level-secured profile."""
    result = (
        client.table("profiles")
        .select("id, full_name, role, is_active")
        .eq("id", auth_user.id)
        .maybe_single()
        .execute()
    )
    profile = result.data
    if not isinstance(profile, dict):
        raise ProfileError("No account profile exists for this user.")

    if profile.get("is_active") is False:
        raise AccountDisabledError("This account has been disabled by an administrator.")

    role = profile.get("role")
    full_name = str(profile.get("full_name") or "").strip()
    email = str(getattr(auth_user, "email", "") or "").strip()
    if not isinstance(role, str) or role not in VALID_ROLES or not full_name or not email:
        raise ProfileError("The account profile is incomplete or has an invalid role.")

    return AuthenticatedUser(
        user_id=str(auth_user.id),
        email=email,
        full_name=full_name,
        role=role,
    )


def complete_login(client: Client, session: Any, auth_user: Any) -> AuthenticatedUser:
    if session is None or auth_user is None:
        raise ProfileError("The account has no active session. Confirm its email and sign in.")
    _save_session(session)
    try:
        return load_user_profile(client, auth_user)
    except (APIError, ProfileError):
        clear_local_session()
        raise


def restore_authenticated_user(
    client: Client,
) -> tuple[AuthenticatedUser | None, str | None]:
    """Refresh and verify the current Streamlit session on each app rerun."""
    tokens = st.session_state.get("supabase_tokens")
    if not tokens:
        return None, None

    try:
        client.auth.set_session(tokens["access_token"], tokens["refresh_token"])
        response = client.auth.get_user()
        session = client.auth.get_session()
    except (AuthRetryableError, httpx.HTTPError):
        return None, "Could not reach Supabase to verify your sign-in. Check your connection and retry."
    except AuthError:
        clear_local_session()
        return None, "Your sign-in has expired. Please sign in again."

    auth_user = response.user
    if auth_user is None or session is None:
        clear_local_session()
        return None, "Your sign-in could not be verified. Please sign in again."

    _save_session(session)
    try:
        return load_user_profile(client, auth_user), None
    except AccountDisabledError:
        clear_local_session()
        return None, "This account has been disabled. Contact your institution administrator."
    except ProfileError:
        clear_local_session()
        return None, (
            "This account has no valid profile. Confirm supabase/schema.sql is applied "
            "and Admin/Teacher roles are provisioned by an administrator."
        )
    except APIError:
        return None, "Could not load your account profile from Supabase. Check the database setup and retry."
    except httpx.HTTPError:
        return None, "Could not reach Supabase to load your account profile. Check your connection and retry."


def sign_out(client: Client) -> bool:
    """Revoke this session when possible and always remove its local tokens."""
    try:
        client.auth.sign_out({"scope": "local"})
    except (AuthError, httpx.HTTPError):
        was_revoked = False
    else:
        was_revoked = True
    finally:
        clear_local_session()
    return was_revoked


def list_profiles(
    client: Client,
    user_ids: list[str] | None = None,
    role: str | None = None,
) -> list[dict[str, Any]]:
    """List profiles; RLS allows this query only for an active Admin."""
    query = client.table("profiles").select("id, full_name, role, is_active, created_at")
    if user_ids is not None:
        if not user_ids:
            return []
        query = query.in_("id", user_ids)
    if role is not None:
        if role not in VALID_ROLES:
            raise ValueError("Invalid account role.")
        query = query.eq("role", role)
    result = query.order("created_at", desc=True).execute()
    return result.data or []


def update_profile_role(client: Client, user_id: str, role: str) -> None:
    if role not in VALID_ROLES:
        raise ValueError("Invalid account role.")
    client.rpc(
        "admin_set_profile_role",
        {"target_user_id": user_id, "new_role": role},
    ).execute()


def update_profile_active(client: Client, user_id: str, is_active: bool) -> None:
    client.rpc(
        "admin_set_profile_active",
        {"target_user_id": user_id, "new_is_active": is_active},
    ).execute()


def set_auth_user_banned(admin_client: Client, user_id: str, banned: bool) -> None:
    duration = "876000h" if banned else "none"
    admin_client.auth.admin.update_user_by_id(
        user_id,
        {"ban_duration": duration},
    )

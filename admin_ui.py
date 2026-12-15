"""Admin-only account management backed by Supabase profiles and Auth."""

import httpx
import pandas as pd
import streamlit as st
from postgrest.exceptions import APIError
from supabase import Client
from supabase_auth.errors import AuthApiError

from auth import (
    AuthenticatedUser,
    list_profiles,
    set_auth_user_banned,
    update_profile_active,
    update_profile_role,
)
from database.supabase_client import get_supabase_admin_client
from ui import heading, table


PAGE_SIZE = 50
ACCOUNT_ROLES = ["Student", "Teacher", "Admin"]


def _render_role_form(client: Client, users: list[dict], labels: dict[str, str]) -> None:
    with st.container(border=True):
        st.subheader("Change account role")
        st.caption("Only the role is changed. The target user must already have registered.")
        with st.form("admin_change_role"):
            target_id = st.selectbox(
                "Account",
                list(labels),
                format_func=lambda value: labels[value],
                key="admin_role_target",
            )
            target = next(user for user in users if user["id"] == target_id)
            current_role = target["role"]
            options = ACCOUNT_ROLES
            role = st.selectbox(
                "New role",
                options,
                index=options.index(current_role) if current_role in options else 0,
                key="admin_new_role",
            )
            submitted = st.form_submit_button("Save role", type="primary")
        if not submitted:
            return
        if role == current_role:
            st.info("This account already has that role.")
            return
        try:
            update_profile_role(client, target_id, role)
        except (APIError, httpx.HTTPError):
            st.error("Could not change the role. Check the database setup and that you are an active Admin.")
            return
        st.session_state["admin_notice"] = f"Updated {labels[target_id]}'s role to {role}."
        st.rerun()


def _render_access_form(
    client: Client,
    admin_client: Client,
    users: list[dict],
    labels: dict[str, str],
) -> None:
    with st.container(border=True):
        st.subheader("Account access")
        st.caption(
            "Disabling blocks app access in the profile and bans Supabase sign-in. "
            "Re-enabling reverses both."
        )
        with st.form("admin_change_access"):
            target_id = st.selectbox(
                "Account",
                list(labels),
                format_func=lambda value: labels[value],
                key="admin_access_target",
            )
            target = next(user for user in users if user["id"] == target_id)
            is_active = target["is_active"]
            is_banned = target["is_banned"]
            if is_active and not is_banned:
                action = "Disable account"
            elif not is_active and not is_banned:
                action = "Retry sign-in ban"
            else:
                action = "Re-enable account"
            submitted = st.form_submit_button(
                action,
                type="primary",
            )
        if not submitted:
            return

        if action == "Disable account":
            try:
                update_profile_active(client, target_id, False)
            except (APIError, httpx.HTTPError):
                st.error("Could not block app access. The profile was not changed.")
                return
            try:
                set_auth_user_banned(admin_client, target_id, True)
            except (AuthApiError, httpx.HTTPError):
                st.error(
                    "App access is now blocked, but Supabase sign-in could not be banned. "
                    "Retry after checking the server-side service role key."
                )
                return
            st.session_state["admin_notice"] = f"Disabled {labels[target_id]}."
        elif action == "Retry sign-in ban":
            try:
                set_auth_user_banned(admin_client, target_id, True)
            except (AuthApiError, httpx.HTTPError):
                st.error(
                    "App access remains blocked, but Supabase sign-in could not be banned. "
                    "Retry after checking the server-side service role key."
                )
                return
            st.session_state["admin_notice"] = f"Completed the sign-in ban for {labels[target_id]}."
        else:
            try:
                update_profile_active(client, target_id, True)
            except (APIError, httpx.HTTPError):
                st.error("Could not restore app access. The profile remains inactive.")
                return
            try:
                set_auth_user_banned(admin_client, target_id, False)
            except (AuthApiError, httpx.HTTPError):
                st.error(
                    "App access is restored, but Supabase sign-in remains banned. "
                    "Retry after checking the server-side service role key."
                )
                return
            st.session_state["admin_notice"] = f"Re-enabled {labels[target_id]}."
        st.rerun()


def render_user_management(client: Client, current_user: AuthenticatedUser) -> None:
    heading(
        "User Management",
        "Review registered accounts, assign trusted roles, and disable or restore access.",
    )
    if current_user.role != "Admin":
        st.error("Only an Admin can manage accounts.")
        return

    notice = st.session_state.pop("admin_notice", None)
    if notice:
        st.success(notice)

    admin_client, setup_error = get_supabase_admin_client()
    if admin_client is None:
        st.warning(setup_error or "Supabase Admin API is not configured.")
        st.caption(
            "Add a server-only service role key to [supabase_admin] in "
            ".streamlit/secrets.toml. Never expose or commit that key."
        )
        return

    page = st.number_input("Account page", min_value=1, value=1, step=1, key="admin_account_page")
    try:
        auth_users = admin_client.auth.admin.list_users(page=int(page), per_page=PAGE_SIZE)
        profiles = list_profiles(client, [str(account.id) for account in auth_users])
    except (AuthApiError, APIError, httpx.HTTPError):
        st.error("Could not load accounts. Check Supabase Admin credentials and the profile SQL setup.")
        return

    profile_by_id = {profile["id"]: profile for profile in profiles}
    account_rows = []
    account_by_id = {}
    for account in auth_users:
        profile = profile_by_id.get(str(account.id))
        if profile is None:
            continue
        record = {
            "id": str(account.id),
            "name": profile["full_name"],
            "email": account.email or "",
            "role": profile["role"],
            "is_active": bool(profile["is_active"]),
            "is_banned": bool(account.banned_until),
            "created": account.created_at,
        }
        account_by_id[record["id"]] = record
        account_rows.append(
            {
                "Name": record["name"],
                "Email": record["email"],
                "Role": record["role"],
                "Access": (
                    "Active"
                    if record["is_active"] and not record["is_banned"]
                    else "Disabled"
                    if not record["is_active"] and record["is_banned"]
                    else "Needs attention"
                ),
                "Created": record["created"],
            }
        )

    table(pd.DataFrame(account_rows, columns=["Name", "Email", "Role", "Access", "Created"]))
    st.caption(
        f"Showing page {int(page)} · up to {PAGE_SIZE} accounts. "
        "The first Admin must be promoted manually in the trusted Supabase SQL Editor."
    )

    selectable = {
        user_id: f"{record['name']} · {record['email']} · {record['role']}"
        for user_id, record in account_by_id.items()
        if user_id != current_user.user_id
    }
    if not selectable:
        st.info("There are no other registered accounts on this page to manage.")
        return

    _render_role_form(client, list(account_by_id.values()), selectable)
    _render_access_form(admin_client=admin_client, client=client, users=list(account_by_id.values()), labels=selectable)

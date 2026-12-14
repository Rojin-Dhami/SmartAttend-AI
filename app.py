"""Streamlit entry point for SmartAttend AI."""

from pathlib import Path

import streamlit as st

from auth import get_supabase_client, restore_authenticated_user, sign_out
from auth_ui import render_auth_page
from demo_data import create_demo_data
from ui import PAGE_RENDERERS, apply_style


ROOT = Path(__file__).resolve().parent
LOGO = ROOT / "assets" / "smartattend-logo.svg"
ROLE_PAGES = {
    "Admin": list(PAGE_RENDERERS),
    "Teacher": [page for page in PAGE_RENDERERS if page != "Teachers"],
    "Student": ["Dashboard", "Attendance Records", "Reports & Analytics", "Settings"],
}


def main():
    st.set_page_config(
        page_title="SmartAttend AI",
        page_icon=str(LOGO),
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.logo(str(LOGO), size="large")
    apply_style()

    client, setup_error = get_supabase_client()
    if client is None:
        render_auth_page(None, setup_error)
        return

    user, auth_error = restore_authenticated_user(client)
    if user is None:
        if auth_error:
            st.error(auth_error)
        render_auth_page(client)
        return

    if "demo_data" not in st.session_state:
        st.session_state.demo_data = create_demo_data()

    with st.sidebar:
        st.caption("SIGNED IN AS")
        st.markdown(f"**{user.full_name}**")
        st.caption(user.email)
        st.caption(user.role)
        st.divider()
        page = st.radio(
            "Workspace",
            ROLE_PAGES[user.role],
            key=f"navigation_{user.role}",
            label_visibility="collapsed",
        )
        st.divider()
        if st.button("Sign out", key="sign_out", width="stretch"):
            if not sign_out(client):
                st.session_state["auth_notice"] = (
                    "You are signed out of this app, but Supabase could not revoke the remote session."
                )
            st.rerun()

    st.caption(
        f"WORKSPACE / {user.role.upper()} / {page.upper()} · "
        "Attendance and directory data are still synthetic samples."
    )
    PAGE_RENDERERS[page](st.session_state.demo_data, user.role)
    st.divider()
    st.caption("SmartAttend AI · Supabase account · No live attendance is recorded")


if __name__ == "__main__":
    main()

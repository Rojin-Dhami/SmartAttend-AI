"""Streamlit entry point for SmartAttend AI."""

from pathlib import Path

import streamlit as st

from admin_ui import render_user_management
from attendance_ui import face_attendance_page, voice_attendance_page
from auth import restore_authenticated_user, sign_out
from auth_ui import render_auth_page
from database.supabase_client import get_supabase_client
from face_ui import face_registration_page
from management_ui import (
    classes_page,
    dashboard,
    profile_page,
    students_page,
    teachers_page,
)
from records_ui import records_page
from reports_ui import attendance_overview, reports_page
from ui import PAGE_RENDERERS, apply_style
from voice_ui import voice_registration_page


ROOT = Path(__file__).resolve().parent
LOGO = ROOT / "assets" / "smartattend-logo.svg"
ROLE_PAGES = {
    "Admin": [
        "Dashboard", "Students", "Teachers", "Classes & Subjects",
        "Face Registration", "Voice Registration", "Face Attendance", "Voice Attendance", "Attendance Records",
        "Reports & Analytics", "Settings", "My Profile", "User Management",
    ],
    "Teacher": [
        "Dashboard", "Students", "Classes & Subjects", "Face Attendance",
        "Voice Attendance", "Attendance Records", "Reports & Analytics",
        "Settings", "My Profile",
    ],
    "Student": [
        "Dashboard", "Classes & Subjects", "Attendance Records",
        "Reports & Analytics", "Settings", "My Profile",
    ],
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
        "Academic directory data is loaded from Supabase."
    )
    if page == "Dashboard":
        dashboard(client, user)
        attendance_overview(client, user)
    elif page == "Students":
        students_page(client, user)
    elif page == "Teachers":
        teachers_page(client, user)
    elif page == "Classes & Subjects":
        classes_page(client, user)
    elif page == "Face Registration":
        face_registration_page(client, user)
    elif page == "Voice Registration":
        voice_registration_page(client, user)
    elif page == "Face Attendance":
        face_attendance_page(client, user)
    elif page == "Voice Attendance":
        voice_attendance_page(client, user)
    elif page == "Attendance Records":
        records_page(client, user)
    elif page == "Reports & Analytics":
        reports_page(client, user)
    elif page == "My Profile":
        profile_page(client, user)
    elif page == "User Management":
        render_user_management(client, user)
    else:
        PAGE_RENDERERS[page]()
    st.divider()
    st.caption("SmartAttend AI · Supabase account")


if __name__ == "__main__":
    main()

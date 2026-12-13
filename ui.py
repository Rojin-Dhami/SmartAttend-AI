"""Shared presentation and page renderers for the frontend-only demo."""

from datetime import date
import re

import altair as alt
import pandas as pd
import streamlit as st

from demo_data import attendance_rate, scoped_data


def apply_style():
    st.markdown(
        """
        <style>
        .stApp {background: #f7f9fc;}
        .block-container {padding: 2rem; max-width: 1440px;}
        [data-testid="stSidebar"] {background: #ffffff; border-right: 1px solid #e2e8f0;}
        h1, h2, h3 {letter-spacing: -0.025em; color: #172b3a;}
        [data-testid="stMetric"] {
            background: white; border: 1px solid #e2e8f0;
            border-radius: 10px; padding: 16px 20px;
        }
        [data-testid="stMetricValue"] {font-size: 1.8rem; color: #0f766e;}
        [data-testid="stMetricLabel"] {color: #526477;}
        [data-testid="stMetricLabel"] p {white-space: normal;}
        [data-testid="stSidebar"] [role="radiogroup"] {gap: 0.35rem;}
        [data-testid="stSidebar"] [role="radiogroup"] label {padding: 0.3rem 0;}
        .stButton button {border-radius: 7px;}
        @media (max-width: 1100px) {
            [data-testid="stMain"] [data-testid="stHorizontalBlock"] {flex-wrap: wrap;}
            [data-testid="stMain"] [data-testid="stColumn"] {
                flex: 1 1 240px; min-width: min(100%, 240px); width: auto;
            }
        }
        @media (max-width: 640px) {
            .block-container {padding: 1rem;}
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def heading(title, subtitle):
    st.title(title)
    st.caption(subtitle)
    st.space("small")


def table(frame):
    st.dataframe(frame, hide_index=True, width="stretch")


def metrics(items):
    for column, (label, value) in zip(st.columns(len(items)), items):
        column.metric(label, value)


def valid_email(value):
    return re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value.strip()) is not None


def trend_chart(records):
    if records.empty:
        st.info("No attendance data for this selection.")
        return
    trend = (
        records.assign(Attended=records["Status"].isin(["Present", "Late"]))
        .groupby("Date", as_index=False)["Attended"].mean()
        .rename(columns={"Attended": "Attendance"})
    )
    trend["Attendance"] *= 100
    chart = (
        alt.Chart(trend)
        .mark_line(color="#0f766e", point=True, strokeWidth=2.5)
        .encode(
            x=alt.X("Date:T", title=None),
            y=alt.Y("Attendance:Q", title="Attendance (%)", scale=alt.Scale(domain=[0, 100])),
            tooltip=[alt.Tooltip("Date:T"), alt.Tooltip("Attendance:Q", format=".1f")],
        )
        .properties(height=260)
    )
    st.altair_chart(chart, width="stretch")


def status_chart(records):
    if records.empty:
        st.info("No attendance data for this selection.")
        return
    counts = records["Status"].value_counts().rename_axis("Status").reset_index(name="Records")
    chart = (
        alt.Chart(counts)
        .mark_bar(cornerRadiusEnd=4)
        .encode(
            x=alt.X("Records:Q", title="Records"),
            y=alt.Y("Status:N", title=None, sort=["Present", "Late", "Absent", "Excused"]),
            color=alt.Color(
                "Status:N",
                scale=alt.Scale(
                    domain=["Present", "Late", "Absent", "Excused"],
                    range=["#0f766e", "#d97706", "#dc5960", "#64748b"],
                ),
                legend=None,
            ),
            tooltip=["Status", "Records"],
        )
        .properties(height=260)
    )
    st.altair_chart(chart, width="stretch")


def dashboard(data, role):
    visible = scoped_data(data, role)
    records = visible["records"]
    latest = records["Date"].max()
    recent = records[records["Date"] == latest]
    heading(
        "Your attendance, at a glance" if role == "Student" else "Dashboard",
        f"Welcome back. Here is your demo overview · Latest sample day: {latest:%d %b %Y}",
    )
    if role == "Student":
        metrics([
            ("Attendance", f"{attendance_rate(records):.1f}%"),
            ("Attended", str(records["Status"].isin(["Present", "Late"]).sum())),
            ("Absences", str((records["Status"] == "Absent").sum())),
            ("Sessions", str(len(records))),
        ])
    else:
        metrics([
            ("Students", str(len(visible["students"]))),
            ("Classes", str(len(visible["classes"]))),
            ("Attendance", f"{attendance_rate(recent):.1f}%"),
            ("Absent", str((recent["Status"] == "Absent").sum())),
        ])
        st.caption("Attendance and absence cards reflect the latest sample day.")
    st.space("medium")
    left, right = st.columns([2, 1])
    with left:
        with st.container(border=True):
            st.subheader("Attendance trend")
            st.caption("Last 15 school days · Synthetic classroom sessions")
            trend_chart(records)
    with right:
        with st.container(border=True):
            st.subheader("Attendance breakdown")
            st.caption("All sample sessions")
            status_chart(records)
    st.caption("Attendance % = (Present + Late) / all listed records. Excused records remain in the total.")
    left, right = st.columns([2, 1])
    with left:
        st.subheader("Recent attendance")
        table(records.sort_values(["Date", "Student ID"], ascending=[False, True]).head(8))
    with right:
        st.subheader("Workspace notes")
        st.info("All figures are demo data, not live institutional records.")
        if role != "Student":
            st.markdown("**Ready for the next stage**")
            st.caption("Face and voice attendance have dedicated preview pages. Camera and microphone processing are not enabled.")
        else:
            st.caption("Your demo profile is Aanya Shah, Class 10-A. Only your attendance is shown.")


def students_page(data, role):
    visible = scoped_data(data, role)
    heading("Students", "Browse your student directory and organize students by class.")
    left, right = st.columns([2, 1])
    search = left.text_input("Search students", placeholder="Name or student ID")
    selected = right.selectbox("Class", ["All classes", *visible["classes"]["Class"].tolist()], key="student_class")
    students = visible["students"]
    if search.strip():
        query = search.strip()
        students = students[
            students["Name"].str.contains(query, case=False, regex=False)
            | students["Student ID"].str.contains(query, case=False, regex=False)
        ]
    if selected != "All classes":
        students = students[students["Class"] == selected]
    st.caption(f"{len(students)} students found")
    if students.empty:
        st.info("No students match these filters.")
    table(students)
    if role != "Admin":
        st.caption("Teachers can browse students in assigned classes. Directory editing is available in the Admin demo.")
        return
    with st.expander("Add a demo student"):
        st.caption("Directory only: adding a student does not create attendance records.")
        with st.form("add_student", clear_on_submit=True):
            first, second = st.columns(2)
            name = first.text_input("Full name")
            email = second.text_input("Email", placeholder="student@example.edu")
            class_name = first.selectbox("Assign class", data["classes"]["Class"].tolist())
            roll = second.number_input("Roll number", min_value=1, step=1)
            submitted = st.form_submit_button("Add student", type="primary")
        if submitted:
            existing = data["students"]
            if not name.strip() or not valid_email(email):
                st.error("Enter a full name and a valid email address.")
            elif ((existing["Class"] == class_name) & (existing["Roll no."] == roll)).any():
                st.error("That roll number is already used in this class.")
            elif existing["Email"].str.casefold().eq(email.strip().casefold()).any():
                st.error("A student with that email already exists.")
            else:
                identifier = f"ST{max(int(value[2:]) for value in existing['Student ID']) + 1:03d}"
                data["students"] = pd.concat([existing, pd.DataFrame([{
                    "Student ID": identifier, "Name": name.strip(), "Class": class_name,
                    "Roll no.": int(roll), "Email": email.strip(),
                }])], ignore_index=True)
                st.session_state.student_added = f"{name.strip()} added to the demo directory."
                st.rerun()
    if "student_added" in st.session_state:
        st.success(st.session_state.pop("student_added"))


def teachers_page(data, role):
    heading("Teachers", "An overview of faculty, subjects and class assignments.")
    metrics([("Teachers", str(len(data["teachers"]))), ("Classes", str(len(data["classes"]))), ("Subjects", str(data["subjects"]["Subject"].nunique()))])
    st.space("medium")
    table(data["teachers"])
    with st.expander("Add a demo teacher"):
        with st.form("add_teacher", clear_on_submit=True):
            name = st.text_input("Teacher name")
            email = st.text_input("Teacher email")
            subject = st.selectbox("Primary subject", sorted(data["subjects"]["Subject"].unique()))
            assigned = st.multiselect("Assigned classes", data["classes"]["Class"].tolist())
            submitted = st.form_submit_button("Add teacher", type="primary")
        if submitted:
            if not name.strip() or not valid_email(email) or not assigned:
                st.error("Enter a name, valid email and at least one assigned class.")
            elif data["teachers"]["Email"].str.casefold().eq(email.strip().casefold()).any():
                st.error("A teacher with that email already exists.")
            else:
                data["teachers"] = pd.concat([data["teachers"], pd.DataFrame([{
                    "Teacher ID": f"TC{len(data['teachers']) + 1:03d}", "Name": name.strip(),
                    "Email": email.strip(), "Subject": subject, "Assigned classes": ", ".join(assigned),
                }])], ignore_index=True)
                st.session_state.teacher_added = "Teacher added to the demo directory."
                st.rerun()
    if "teacher_added" in st.session_state:
        st.success(st.session_state.pop("teacher_added"))
    st.caption("Demo directory assignments do not change the fixed Teacher demo profile or grant access.")


def classes_page(data, role):
    visible = scoped_data(data, role)
    heading("Classes & Subjects", "Keep classes, sections and teaching subjects in one place.")
    classes_tab, subjects_tab = st.tabs(["Classes & sections", "Subjects"])
    with classes_tab:
        counts = visible["students"].groupby("Class").size().rename("Students")
        table(visible["classes"].join(counts, on="Class").fillna({"Students": 0}))
        if role == "Admin":
            with st.expander("Add a demo class"):
                with st.form("add_class", clear_on_submit=True):
                    level = st.text_input("Grade or program", placeholder="Grade 12 or BSc Year 1")
                    section = st.text_input("Section", placeholder="A")
                    room = st.text_input("Room")
                    teacher = st.selectbox("Class teacher", data["teachers"]["Name"].tolist())
                    submitted = st.form_submit_button("Add class", type="primary")
                if submitted:
                    class_name = f"{level.strip()}-{section.strip().upper()}"
                    if not level.strip() or not section.strip() or not room.strip():
                        st.error("Enter a grade or program, section and room.")
                    elif data["classes"]["Class"].str.casefold().eq(class_name.casefold()).any():
                        st.error("That class already exists.")
                    else:
                        data["classes"] = pd.concat([data["classes"], pd.DataFrame([{
                            "Class": class_name, "Level": level.strip(), "Section": section.strip().upper(),
                            "Room": room.strip(), "Class teacher": teacher,
                        }])], ignore_index=True)
                        st.session_state.class_added = "Class added. You can now assign students and subjects."
                        st.rerun()
            if "class_added" in st.session_state:
                st.success(st.session_state.pop("class_added"))
    with subjects_tab:
        table(visible["subjects"])
        if role == "Admin":
            with st.expander("Assign a demo subject"):
                with st.form("add_subject", clear_on_submit=True):
                    class_name = st.selectbox("Subject class", data["classes"]["Class"].tolist())
                    subject = st.text_input("Subject name")
                    teacher = st.selectbox("Subject teacher", data["teachers"]["Name"].tolist())
                    submitted = st.form_submit_button("Assign subject", type="primary")
                if submitted:
                    subjects = data["subjects"]
                    if not subject.strip():
                        st.error("Enter a subject name.")
                    elif ((subjects["Class"] == class_name) & subjects["Subject"].str.casefold().eq(subject.strip().casefold())).any():
                        st.error("This subject is already assigned to this class.")
                    else:
                        data["subjects"] = pd.concat([subjects, pd.DataFrame([{
                            "Class": class_name, "Subject": subject.strip(), "Teacher": teacher,
                        }])], ignore_index=True)
                        st.session_state.subject_added = "Subject assigned in this demo session."
                        st.rerun()
            if "subject_added" in st.session_state:
                st.success(st.session_state.pop("subject_added"))


def attendance_preview(data, role, method):
    visible = scoped_data(data, role)
    heading(f"{method} Attendance", f"Prepare a classroom session · {method.lower()} recognition is planned, not enabled.")
    st.info("Preview only. No camera or microphone is accessed, and no attendance will be recorded.")
    left, right = st.columns([1, 2])
    with left:
        with st.container(border=True):
            st.subheader("Session setup")
            class_name = st.selectbox("Class", visible["classes"]["Class"].tolist(), key=f"{method}_class")
            subjects = visible["subjects"].loc[visible["subjects"]["Class"] == class_name, "Subject"].tolist()
            st.selectbox("Subject", subjects, key=f"{method}_subject", disabled=not subjects)
            st.date_input("Session date", date.today(), key=f"{method}_date")
            st.button(f"Start {method.lower()} attendance", disabled=True, width="stretch", type="primary")
            st.caption("Available in a future development stage.")
    with right:
        with st.container(border=True):
            st.subheader("Camera preview" if method == "Face" else "Voice roll-call preview")
            st.markdown("### 📷 Camera not connected" if method == "Face" else "### 🎙️ Microphone not connected")
            st.caption(
                "Future sessions will use a laptop or mobile camera to identify enrolled students."
                if method == "Face"
                else "Future sessions will support voice-assisted roll calls as an alternative to camera attendance."
            )
            st.divider()
            st.markdown("**Planned workflow**")
            st.markdown(
                "1. Choose a class and subject.\n"
                "2. Start a consent-aware recognition session.\n"
                "3. Review suggested matches and resolve unknown students.\n"
                "4. Confirm attendance before saving."
            )
    st.subheader("Class roster")
    roster = visible["students"][visible["students"]["Class"] == class_name].copy()
    roster["Session status"] = "Not started"
    table(roster[["Student ID", "Name", "Roll no.", "Session status"]])


def face_page(data, role):
    attendance_preview(data, role, "Face")


def voice_page(data, role):
    attendance_preview(data, role, "Voice")


def record_filters(visible, prefix):
    records = visible["records"]
    with st.container(border=True):
        first, second, third = st.columns(3)
        start = first.date_input("From date", records["Date"].min(), key=f"{prefix}_from")
        end = second.date_input("To date", records["Date"].max(), key=f"{prefix}_to")
        class_name = third.selectbox("Class", ["All classes", *visible["classes"]["Class"].tolist()], key=f"{prefix}_class")
        first, second, third = st.columns(3)
        subject_options = visible["subjects"]
        if class_name != "All classes":
            subject_options = subject_options[subject_options["Class"] == class_name]
        subject = first.selectbox("Subject", ["All subjects", *sorted(subject_options["Subject"].unique())], key=f"{prefix}_subject")
        status = second.selectbox("Status", ["All statuses", "Present", "Late", "Absent", "Excused"], key=f"{prefix}_status")
        student_options = visible["students"]
        if class_name != "All classes":
            student_options = student_options[student_options["Class"] == class_name]
        names = student_options.set_index("Student ID")["Name"].to_dict()
        student = third.selectbox(
            "Student", ["All students", *names],
            format_func=lambda value: f"{value} · {names[value]}" if value in names else value,
            key=f"{prefix}_student",
        )
    if start > end:
        st.error("From date must be on or before To date.")
        return records.iloc[:0]
    filtered = records[(records["Date"] >= start) & (records["Date"] <= end)]
    for column, value, all_label in [
        ("Class", class_name, "All classes"), ("Subject", subject, "All subjects"),
        ("Status", status, "All statuses"), ("Student ID", student, "All students"),
    ]:
        if value != all_label:
            filtered = filtered[filtered[column] == value]
    return filtered


def records_page(data, role):
    heading("Attendance Records", "Explore personal or classroom history with flexible filters.")
    records = record_filters(scoped_data(data, role), "records")
    st.caption(f"{len(records)} records · Synthetic demo history")
    if records.empty:
        st.info("No records match this selection. Try a wider date range or different filters.")
    ordered = records.sort_values(["Date", "Student ID"], ascending=[False, True])
    table(ordered)
    st.download_button(
        "Download filtered CSV", ordered.to_csv(index=False).encode("utf-8"),
        file_name="smartattend-records.csv", mime="text/csv", disabled=records.empty,
    )


def reports_page(data, role):
    heading("Reports & Analytics", "Understand attendance patterns and spot students who may need support.")
    records = record_filters(scoped_data(data, role), "reports")
    if records.empty:
        st.info("No records to analyze for these filters.")
        return
    metrics([
        ("Attendance", f"{attendance_rate(records):.1f}%"),
        ("Sessions listed", str(len(records))),
        ("Present or late", str(records["Status"].isin(["Present", "Late"]).sum())),
        ("Absent", str((records["Status"] == "Absent").sum())),
    ])
    st.caption("Present + Late count as attended. All listed records, including Excused, form the total. Metrics reflect the active filters.")
    left, right = st.columns([2, 1])
    with left:
        st.subheader("Attendance over time")
        trend_chart(records)
    with right:
        st.subheader("Status summary")
        status_chart(records)
    group = ["Student ID", "Name", "Class"]
    summary = records.assign(Attended=records["Status"].isin(["Present", "Late"])).groupby(group, as_index=False).agg(
        Sessions=("Status", "size"), Attended=("Attended", "sum"),
    )
    summary["Attendance %"] = (summary["Attended"] / summary["Sessions"] * 100).round(1)
    summary["Review"] = summary["Attendance %"].map(lambda value: "Below 75%" if value < 75 else "On track")
    st.subheader("My attendance summary" if role == "Student" else "Student attendance summary")
    table(summary)
    st.caption("75% is an illustrative review threshold, not an institution policy.")
    st.download_button("Download summary CSV", summary.to_csv(index=False).encode("utf-8"), "smartattend-summary.csv", "text/csv")


def settings_page(data, role):
    heading("Settings", "Customize your demo workspace and review the prototype's boundaries.")
    preferences = st.session_state.get("preferences", {})
    with st.form("workspace_settings"):
        institution = st.text_input("Institution name", value=preferences.get("institution", "Greenwood Academy"))
        institution_type = st.selectbox(
            "Institution type", ["School", "College"],
            index=0 if preferences.get("institution_type", "School") == "School" else 1,
        )
        email_updates = st.checkbox("Attendance email summaries (preview)", value=preferences.get("email_updates", False))
        st.caption("Preferences are session-only. No emails are sent. The institution type does not change sample data.")
        submitted = st.form_submit_button("Save demo preferences", type="primary")
    if submitted:
        if not institution.strip():
            st.error("Enter an institution name.")
        else:
            st.session_state.preferences = {
                "institution": institution.strip(), "institution_type": institution_type,
                "email_updates": email_updates,
            }
            st.success("Preferences saved for this browser session only.")
    st.subheader("Prototype capabilities")
    table(pd.DataFrame([
        {"Capability": "Navigation, charts, filters and CSV export", "Availability": "Available with synthetic data"},
        {"Capability": "Directory forms", "Availability": "Admin demo · Session only"},
        {"Capability": "Face and voice recognition", "Availability": "Planned · No device access"},
        {"Capability": "Authentication, database and attendance recording", "Availability": "Not implemented"},
    ]))
    st.caption(f"Selected demo role: {role}. Role-specific views are a UI demonstration, not secure authorization.")


PAGE_RENDERERS = {
    "Dashboard": dashboard,
    "Students": students_page,
    "Teachers": teachers_page,
    "Classes & Subjects": classes_page,
    "Face Attendance": face_page,
    "Voice Attendance": voice_page,
    "Attendance Records": records_page,
    "Reports & Analytics": reports_page,
    "Settings": settings_page,
}

# SmartAttend AI

SmartAttend AI is a Streamlit attendance-management workspace for schools and
colleges. The current development stage connects account and academic-directory
management to Supabase, lets Admins register student faces, and lets teachers take
attendance from class photos. Voice attendance and reports are not implemented yet.

## Run on Windows

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open the local URL printed by Streamlit.

## Configure Supabase

1. Create a Supabase project and copy its project URL and publishable (or legacy
   anon) key.
2. In the Supabase SQL Editor, run [`supabase/schema.sql`](supabase/schema.sql).
   It keeps the existing Auth profile and role setup and adds teachers, classes,
   students, subjects, face templates, attendance, foreign keys, and row-level security
   (RLS). It does not create a Sections table. Re-running the SQL is intended
   to be safe and does not delete existing data.
3. Configure the app using either environment variables:

   ```powershell
   $env:SUPABASE_URL = "https://your-project.supabase.co"
   $env:SUPABASE_KEY = "your-publishable-or-anon-key"
   ```

   Or copy `.streamlit/secrets.toml.example` to
   `.streamlit/secrets.toml` and enter those values. The local secrets file is
   ignored by Git. Environment variables take precedence when both are set.
4. For the Admin **User Management** page to list registered Auth accounts and
   manage Auth access, also set `SUPABASE_SERVICE_ROLE_KEY` in the server
   environment or set the `[supabase_admin] service_role_key` entry in Streamlit
   secrets. This key is server-only; never put it in browser code or commit it.
   The academic CRUD uses the signed-in user's publishable-key client and RLS.
5. In Supabase Auth, configure signup confirmation and password recovery email
   templates to send the `{{ .Token }}` code (6 to 10 digits). Configure production SMTP
   before real users depend on email delivery.
6. To create the first Admin, register and verify the account as a Student, then
   run the commented bootstrap `UPDATE` at the bottom of `supabase/schema.sql`
   in the trusted Supabase SQL Editor, replacing `admin@example.edu`.
7. An active Admin can promote registered accounts to Teacher or Admin from
   **User Management**. Users register themselves as Students. The Admin then
   adds their academic record and optionally links that record to the account.

8. For **Face Registration**, create the encryption key once, then restart the app:

   ```powershell
   .\.venv\Scripts\python.exe scripts\create_face_key.py
   ```

   It adds `[face] encryption_key` to `.streamlit/secrets.toml` without displaying it.
   `FACE_ENCRYPTION_KEY` in the environment also works. Keep a private backup: if the
   key is lost, every student must register again.

The app reads role and account status from `profiles`; signup metadata cannot set
privileged roles. Authenticated users cannot edit profiles directly. The SQL
role/status functions protect Admin changes and prevent self-change or disabling
or demoting the last active Admin.

## Database model and access

- **profiles**: Supabase Auth account ID, full name, role, active status, and
  creation date. Email/password remain managed by Supabase Auth.
- **teachers**: employee number, contact details, and an optional unique link to
  an account profile.
- **classes**: class name, grade/program, section value, room, and optional class
  teacher. A section is stored on the class; it is not a separate table.
- **students**: student number, contact details, optional account link, optional
  class, roll number, and enrollment date.
- **subjects**: subject name/code, class, and optional assigned teacher.

- **face_templates**: one encrypted face template per student, with who gave consent
  and when. Photos are never stored. Only Admins can read or change this table, and
  deleting a student deletes their template.

- **attendance_sessions**, **attendance_records**, **attendance_changes**: one session per
  subject per day, one status per student in it, and a log of later corrections.

Admins can create, view, edit, and delete the academic records. Teachers can
read classes and students assigned either as class teacher or through a subject
assignment. Students can read only their own linked record, class, and subjects.
These row rules are enforced in Supabase, not just hidden by the Streamlit
navigation. Removing a class clears student class links and deletes its subjects;
removing a teacher clears its class and subject assignments.

The Admin **Students** and **Teachers** forms can link an existing account, but
do not create Auth users. Registration and staff-role provisioning remain in the
existing authentication flow and **User Management** page.

## Current scope

- Supabase-backed dashboard counts and Admin CRUD for students, teachers,
  classes, and subjects.
- Teacher views of assigned classes, subjects, and students.
- Student profile and linked academic information.
- Existing login, student registration, email verification, password recovery,
  and Admin account-role/access controls.
- Admin face registration: consent, 3 checked photos, encrypted storage, a match test,
  and deletion.
- Face attendance for teachers and Admins, with a teacher check before saving.
- Attendance records by session or student, with a log of corrections for Admins.
- Voice attendance and reports are placeholders.
- Settings and login tokens remain session-only; durable login is deferred until
  a secure persistent session mechanism is added.

## Face registration

An Admin selects a student, records consent, and takes 3 photos. Each photo must show
one clear face. The photo becomes 128 numbers (an embedding), which are encrypted and
saved. Everything runs on the computer running the app. The first use downloads two
OpenCV models (about 37 MB) into `models/` and checks them against fixed fingerprints:
YuNet for detection (MIT) and SFace for embeddings (Apache 2.0).

A face matches when its average similarity to a student's 3 photos is at least 0.40 and
at least 0.05 above the next student. These limits were measured on the public LFW
dataset, using 373 people and 1,200 strangers, with one clear face per photo:

| Group size | Recognised | Wrong person | Strangers accepted |
|---|---|---|---|
| 40 | 99.6% | 0.0% | 0.13% |
| 300 | 99.6% | 0.0% | 0.95% |

LFW is mostly news photos of adults, so expect different results in a classroom. Test
with people who agreed to take part, using at least 4 photos each in
`data/faces/<person>/` (ignored by Git), and delete the photos afterwards:

```powershell
.\.venv\Scripts\python.exe -m scripts.check_face_accuracy data\faces
```

**Test match** also accepts group photos, from the camera or an uploaded JPG or PNG.
Each student is matched to only one face. In simulated photos of 40 people, 99% of
registered faces 45 pixels wide were recognised, 93% at 28 pixels, and 35% at 16, so
faces under 30 pixels are not checked. For a large class, take several closer photos.

Known limits: a printed photo or a phone screen can fool the system, and browsers only
allow the camera on `localhost` or over HTTPS.

## Taking attendance

1. Open **Face Attendance** and choose the class and subject.
2. Photograph the class, or upload one or more photos. Recognised students are suggested
   as Present, and each is counted once. Photos are never saved.
3. Check the names, then choose a status for everyone else. Nobody is marked absent
   automatically, and nothing is saved until every student has a status.
4. Click **Save attendance**.

It also works by hand, without photos. The database enforces these rules:

- A teacher can take attendance for subjects they teach and for a class they lead.
- Teachers can save or correct only today's attendance. Admins can also use past dates.
- Corrections are logged with who made them. If two people save the same session, the
  second is told instead of overwriting the first.
- Classes and subjects with saved attendance cannot be deleted. Deleting a student also
  deletes their attendance. Admins can delete a session in **Attendance Records**.

"Today" uses Nepal time. For another place, change `school_today()` in
`supabase/schema.sql` and `SCHOOL_TIME_ZONE` in `records_ui.py`. A subject can have only
one session per day.

## Validate

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests use a fake Supabase client to cover role-specific page behavior, academic
record validation and CRUD requests, and the existing authentication flow. No
live Supabase credentials are present in this repository environment, so these
tests do not verify a real project connection or execute the SQL policies. Apply
the schema and sign in with a configured project to validate live RLS and CRUD.

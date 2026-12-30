# SmartAttend AI

SmartAttend AI is a Streamlit attendance-management workspace for schools and
colleges. The current development stage connects account and academic-directory
management to Supabase. Face/voice recognition and attendance recording are not
implemented.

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
   students, subjects, foreign keys, and row-level security (RLS). It does not
   create a Sections table or an attendance table. Re-running the SQL is intended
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
- Attendance records, reports, face attendance, and voice attendance are
  placeholders. No camera, microphone, recognition, or attendance data is used.
- Settings and login tokens remain session-only; durable login is deferred until
  a secure persistent session mechanism is added.

## Validate

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests use a fake Supabase client to cover role-specific page behavior, academic
record validation and CRUD requests, and the existing authentication flow. No
live Supabase credentials are present in this repository environment, so these
tests do not verify a real project connection or execute the SQL policies. Apply
the schema and sign in with a configured project to validate live RLS and CRUD.

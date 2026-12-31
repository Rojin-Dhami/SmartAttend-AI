# AGENTS.md: SmartAttend AI

Instructions for AI coding agents working in this repository.
Based on the code as of **2027-01-01**. If this file and the code disagree, trust
the code and correct this file (see [Keeping this file current](#16-keeping-this-file-current)).

## Mandatory rules

1. **Inspect first.** Read the existing implementation before writing code. Do not
   assume a feature is missing without searching for it.
2. **Do not rewrite, delete, or restructure working code** unless the task needs it.
3. **Follow the existing architecture and conventions** described below.
4. **Never invent** tables, columns, RPC functions, endpoints, or features. Check
   `supabase/schema.sql` and the code.
5. **Preserve existing behaviour**, especially login, roles, and row-level security.
6. **No new dependencies** without a stated reason and the user's agreement.
7. **Ask first** when a requirement is ambiguous or an action could be destructive:
   deleting data, changing live Supabase, rewriting Git history.
8. **Keep it simple** enough for an intermediate Python developer to maintain.
9. **Explain significant changes** and why you made them.
10. **Run the tests** after changes, and say plainly what you did not verify.
11. **Never print, log, commit, or paste secrets**, including the contents of
    `.streamlit/secrets.toml`.

## 1. Project overview

SmartAttend AI is a web app for managing attendance in schools and colleges, used
by three roles: **Admin**, **Teacher**, and **Student**. The long-term goal is
face-based attendance with voice-assisted attendance as an alternative.

| Area | Status |
|---|---|
| Login, student sign-up, email code verification, password reset | Implemented |
| Role-based navigation and Supabase row-level security (RLS) | Implemented |
| Admin create/edit/delete for students, teachers, classes, subjects | Implemented |
| Teacher and Student read-only views, My Profile, dashboard counts | Implemented |
| User Management: change roles, disable/re-enable accounts | Implemented |
| Face Registration (Admin): consent, 3 photos, encrypted template, match test for one person or a group | Implemented |
| Settings page | Session only; nothing is saved to the database |
| Voice Registration (Admin): consent, 3 recordings, encrypted template, match test | Implemented |
| Face and Voice Attendance (teachers and Admins): suggestions, manual check, save | Implemented |
| Attendance Records: by session or student, corrections log, Admin delete | Implemented |
| Reports & Analytics: trend, comparison, low attendance, CSV | Implemented |
| Dashboard: counts, today's attendance, recent sessions | Implemented |
| Login that survives a browser refresh | Deliberately deferred |

## 2. Technology stack

| Purpose | Technology | Declared in `requirements.txt` |
|---|---|---|
| Language | Python; the local `.venv` uses 3.13. Code uses `X \| None`, so 3.10+ | not declared |
| UI and server | Streamlit | `>=1.68,<2` |
| Tables | pandas | `>=2.2,<4` |
| Database and auth client | `supabase` (synchronous client) | `>=2.34,<3` |
| Face detection and embeddings | OpenCV (YuNet and SFace models, run locally) | `>=5.1,<6` |
| Voice embeddings and speech detection | `sherpa-onnx` (CAM++ and Silero models, run locally) | `>=2.0.4,<3` |
| Face and voice template encryption | `cryptography` (Fernet) | `>=46,<52` |
| Charts | Altair, used in `reports_ui.py` | `>=5.5,<7` |
| Database and accounts | Supabase PostgreSQL and Supabase Auth | n/a |
| Tests | `unittest` and Streamlit `AppTest` | standard library / Streamlit |

`httpx`, `postgrest`, and `supabase_auth` are imported directly for their exception
types. They are installed as dependencies of `supabase`.

There is no JavaScript frontend, REST server, ORM, migration tool, linter, CI, or
Docker setup.

## 3. Architecture and structure

One Streamlit process renders the UI and calls Supabase over HTTPS:

```text
Browser -> Streamlit (app.py) -> page functions -> database/queries.py or auth.py -> Supabase
```

```text
app.py                      Entry point: page config, login gate, ROLE_PAGES, page routing
auth.py                     Session restore, AuthenticatedUser, profiles, roles, ban/unban
auth_ui.py                  Sign in, register, verify email, reset password
management_ui.py            Dashboard, Students, Teachers, Classes & Subjects, My Profile
admin_ui.py                 User Management (Admin only)
attendance_ui.py            Face and Voice Attendance pages, which share one unsaved list
records_ui.py               Attendance Records page
reports_ui.py               Reports page and the dashboard's attendance section
attendance_stats.py         Percentages, trends, low attendance, CSV; no Streamlit or database code
face_ui.py                  Face Registration page (Admin only)
voice_ui.py                 Voice Registration page (Admin only)
voice_engine.py             Recording checks, embeddings, and matching; no Streamlit or database code
model_files.py              Downloads AI models and verifies them
face_engine.py              Photo checks, embeddings, and matching; no Streamlit or database code
ui.py                       Shared UI helpers, CSS, placeholder pages, Settings
database/supabase_client.py Creates the user client and the server-only admin client
database/queries.py         Generic create/list/update/delete for the academic tables
database/attendance.py      Reads attendance and calls save_attendance
database/face_templates.py  Encrypts, saves, and loads face templates
database/voice_templates.py The same for voices, using the same key
scripts/                    create_face_key.py, check_face_accuracy.py, seed_demo.py
models/                     Downloaded AI models (git-ignored)
supabase/schema.sql         Whole database: tables, indexes, functions, trigger, RLS
tests/                      One test file per area; test_app.py covers the pages
assets/smartattend-logo.svg Logo used by app.py and auth_ui.py
.streamlit/config.toml      Theme
.streamlit/secrets.toml     Local credentials (git-ignored)
```

Every rerun of `app.py` does this: create the client, `restore_authenticated_user`,
show the sidebar for the role, then call the selected page.

## 4. Frontend guidelines

- Reuse the helpers in `ui.py`: `heading`, `table`, `metrics`, `valid_email`. In
  `management_ui.py`, reuse `_display_table`, `_class_select`, `_teacher_select`,
  and `_profile_select`.
- Connected pages take `(client, current_user)`. Placeholder pages take no
  arguments and are listed in `PAGE_RENDERERS` in `ui.py`.
- Theme colours live in `.streamlit/config.toml`; custom CSS lives only in
  `apply_style()`. Keep the restrained teal and grey look.
- Use `width="stretch"`, as existing code does.
- Put inputs in `st.form`, with one expander each for Add, Edit, and Delete. A
  delete needs a ticked confirmation checkbox.
- Do not use `clear_on_submit=True` on forms with validation: it wipes the user's
  input when validation fails.
- **A keyed widget keeps its old value when only `value=` changes.** If a form
  shows a selected record, include the record ID in each widget key, as the Edit
  forms do with `f"edit_{selected_id}"`. Otherwise Save can overwrite the wrong record.
- To show a message after `st.rerun()`, store it in session state and pop it on
  the next run. Existing keys: `database_notice`, `admin_notice`, `auth_notice`.
- Never show made-up figures as real data. Use an `st.info` empty state.

## 5. Backend guidelines

There is no separate backend. Server-side logic is Python in the Streamlit process
plus SQL functions and policies in Supabase.

- Keep database calls out of page code. Use `database/queries.py` for academic
  tables and `auth.py` for profiles and accounts.
- `queries.py` only allows known tables and filters. When adding a table or filter,
  update `RECORD_COLUMNS`, `RECORD_ORDER`, and `RECORD_FILTERS`.
- Pass the `client` in as an argument. Do not store it globally or in
  `st.cache_resource`: it carries one user's login, and sharing it could leak
  access between users. Only `load_engine` in `face_ui.py` and `load_voice_engine` in
  `voice_ui.py` are cached; they hold no user data.
- Enforce permissions in RLS or SQL functions. Hiding a page is not security.

## 6. Database rules

`supabase/schema.sql` is the source of truth. It is applied by hand in the Supabase
SQL Editor. Agents must not assume a local edit has reached the live database.

| Table | Purpose | Key relationships |
|---|---|---|
| `profiles` | One per Auth account: name, role, `is_active` | `id` -> `auth.users`, cascade delete |
| `teachers` | Teacher directory | `profile_id` -> `profiles`, optional and unique |
| `classes` | Class name, grade, section, room | `class_teacher_id` -> `teachers`, optional |
| `students` | Student directory | `profile_id` -> `profiles`, optional and unique; `class_id` -> `classes`, optional |
| `subjects` | Subject taught to one class | `class_id` -> `classes`, required; `teacher_id` -> `teachers`, optional |
| `face_templates` | One encrypted face template per student, with consent details | `student_id` -> `students`, unique, cascade delete; `registered_by` -> `profiles` |
| `voice_templates` | One encrypted voice template per student | Same as `face_templates` |
| `attendance_sessions` | One per subject per day, with a `version` | `class_id`, `subject_id` (these block deletion); `taken_by`, `updated_by` -> `profiles` |
| `attendance_records` | One status per student in a session | `session_id`, `student_id`, cascade delete |
| `attendance_changes` | Log of corrections | `session_id`, `student_id`, cascade delete; `changed_by` -> `profiles` |

Views `attendance_summary` (counts per session) and `attendance_details` (records with
their date and subject) use `security_invoker`, so RLS applies. Keep that option.

- **There is no sections table.** `section` is a text column on `classes`. Keep it so.
- An academic record and a login account are separate. An Admin links them with
  `profile_id`.
- Deleting a class deletes its subjects and unassigns its students. Deleting a
  teacher clears their class and subject assignments. Deleting an account deletes
  its profile and unlinks its academic record.
- These are unique, ignoring case: employee number, teacher email, class name,
  student number, student email, roll number within a class, and subject name and
  subject code within a class.
- Email addresses for login live in `auth.users`, not `profiles`.

When changing the schema:

- Keep the file safe to rerun: `if not exists`, `create or replace`, and
  `drop policy if exists` before `create policy`.
- `create table if not exists` does not alter an existing table. Add new columns
  with `alter table ... add column if not exists`.
- For every new table: enable RLS, revoke default access, grant only what is
  needed to `authenticated`, and add policies per role.
- **Keep policies fast on large tables.** Write `column in (select public.some_ids())`, which
  runs once per query. Do not call a function with a column as its argument on attendance
  tables: it runs for every record, and made 30 days of sessions take 17 seconds.
- `security definer` functions must use `set search_path = ''`, fully qualified
  names, and `revoke execute ... from public, anon`.
- Tell the user exactly which SQL to run. Never run destructive SQL unasked.

## 7. API conventions

The app exposes no API of its own. It uses these through the `supabase` client:

| Used for | Call |
|---|---|
| Academic tables and profiles | `client.table(...)` |
| Changing a role | RPC `admin_set_profile_role(target_user_id, new_role)` |
| Enabling/disabling a profile | RPC `admin_set_profile_active(target_user_id, new_is_active)` |
| Saving attendance | RPC `save_attendance(target_subject_id, target_date, expected_version, entries)` |
| Today's date for the school | RPC `school_today()` |
| Totals per student for reports | RPC `attendance_student_totals(start_date, end_date, target_class_id, target_subject_id)` |
| Encrypted faces or voices for one subject's class | RPC `attendance_face_templates` or `attendance_voice_templates(target_subject_id, target_model)` |
| Login, sign-up, codes, sign-out | `client.auth.*` |
| Listing accounts, ban/unban | `admin_client.auth.admin.*` |

- Select explicit columns, not `*`.
- An update or delete blocked by RLS returns no rows and no error. `queries.py`
  turns that into `LookupError`; keep that behaviour.
- `maybe_single().execute()` returns `None` when there is no row, not a response
  with `data=None`.

## 8. Authentication and security

- Supabase Auth owns passwords and accounts. Do not add a second auth system.
- Role names are exactly `Admin`, `Teacher`, `Student` (capitalised).
- Public sign-up always creates a `Student`, through the `handle_new_user` trigger.
  Never take a role from sign-up data.
- The first Admin is set by hand in the SQL Editor (see the end of `schema.sql`).
  After that, Admins change roles in User Management. An Admin cannot change or
  disable their own account, or remove the last active Admin.
- Tokens are kept in `st.session_state["supabase_tokens"]` only. Do not put them in
  browser-readable cookies, URLs, or files.
- Disabling an account sets `is_active = false` and also bans it in Supabase Auth.

Who can do what (enforced by RLS):

| Role | Read | Write |
|---|---|---|
| Admin | Everything | Academic tables; roles and status through RPC |
| Teacher | Own profile and teacher record; classes they lead or teach a subject in, with those classes' students and subjects | Nothing |
| Student | Own profile and student record; own class and its subjects | Nothing |

Two clients, never to be mixed:

- `get_supabase_client()` uses the publishable key and obeys RLS. Use it for all
  normal work.
- `get_supabase_admin_client()` uses the service-role key and **bypasses RLS**. Use
  it only in `admin_ui.py` for Auth account management, after checking the user is
  an Admin.

Credentials come from environment variables first (`SUPABASE_URL`, `SUPABASE_KEY`,
`SUPABASE_SERVICE_ROLE_KEY`), then `.streamlit/secrets.toml` (`[supabase]` with
`url` and `key`; `[supabase_admin]` with `service_role_key`).

Face data is sensitive biometric data. These rules were agreed with the user:

- Only Admins register faces, and only after consent is recorded (from a parent or
  guardian for anyone under 18). The camera stays off until then.
- **Never save, log, or upload photos.** Store only encrypted embeddings.
- `[face] encryption_key` (or `FACE_ENCRYPTION_KEY`) encrypts templates. Never replace an
  existing key: saved faces would become unreadable.
- Each template is encrypted together with its student ID, so rows cannot be swapped.
- Teachers cannot read `face_templates`. For face attendance, `attendance_face_templates`
  returns only encrypted templates, only for a subject they may take. The app decrypts
  them in memory and shows names. Never show or store decrypted embeddings.
- There is no liveness check, so a printed photo can fool matching.

Voices follow the same rules, agreed with the user: Admin only, **separate** consent, audio
never saved, encrypted with the same key. There is no check of what was said, and a
recording can fool it.

Attendance rules agreed with the user, enforced in `save_attendance`:

- The subject's teacher, the class teacher, or an Admin can take attendance.
- Teachers save only today's date; Admins can also save past dates.
- Face and voice matches are **suggestions**. Never mark anyone absent automatically, and never save
  until every student has a status the teacher has seen.
- Attendance % is (Present + Late) / (Present + Late + Absent); **Excused is left out**. Always
  use `attendance_stats.py`, so every page shows the same number.
- Low attendance is below 75% by default, and only after 5 counted sessions.
- Attendance tables cannot be written directly. Always use the RPC: it saves everything
  or nothing, logs corrections, and rejects an outdated `version`.

The public demo uses a separate Supabase project. `scripts/seed_demo.py` fills it with
invented people and must keep refusing the real project and any project with other data.
Demo login buttons appear only when a `[demo]` section exists in the secrets. Never add
`[demo]` to the real project, or the service-role key or Admin login to the hosted demo.

## 9. Coding standards

- 4-space indentation, double quotes by default, `snake_case` functions and
  variables, `PascalCase` classes, `UPPER_CASE` constants.
- Prefix module-private helpers with `_`. Name page functions `<name>_page`.
- Start each module with a one-line docstring. Order imports: standard library,
  third-party, local.
- Type-hint functions in `auth.py`, `admin_ui.py`, `management_ui.py`, and
  `database/`. `ui.py` and `auth_ui.py` are mostly unhinted; match the file.
- Comment only what is not obvious. Files are UTF-8 and contain characters such as
  `·`; keep that encoding when editing from PowerShell.

## 10. Errors and validation

- Validate form input before writing. Follow the `_student_values` pattern: show
  `st.error`, return `None`, and send blank optional fields as `None`.
- Read through `_load_records` (returns `None` on failure, so the page must stop)
  and write through `_run_write`.
- Catch specific exceptions: `APIError`, `AuthError`, `httpx.HTTPError`,
  `LookupError`. No bare `except` and no silent failures.
- `client.auth.*` calls raise `AuthRetryableError`, **not** `httpx.HTTPError`, on network
  failure. It is a subclass of `AuthError`, so catch it first when the message differs.
  Table and RPC calls raise `httpx` errors.
- Email codes can be 6 to 10 digits (`CODE_PATTERN` in `auth_ui.py`); this project's
  Supabase sends 8.
- Voice code raises `RecordingError`, used like `PhotoError`.
- Face code raises `PhotoError` (show the message and let the user retry), `ModelError`,
  and `FaceKeyError`.
- `save_attendance` raises `SA409` (saved by someone else) and `SA422` (class list changed);
  `SAVE_ERRORS` in `attendance_ui.py` has the messages.
- For queries that can pass 1,000 rows, use `_fetch_all` in `database/attendance.py`. Build a
  new query for each page: calling `range()` twice on one query does not replace it.
- `_error_text` maps PostgreSQL codes: `23505` duplicate, `23503` still referenced,
  `42501` permission denied.
- Show users plain messages without tokens, keys, or stack traces.
- Passwords need at least 10 characters (`MIN_PASSWORD_LENGTH` in `auth_ui.py`).

## 11. Running, testing, debugging

Windows PowerShell, from the project root:

```powershell
# First-time setup
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Run the app
.\.venv\Scripts\python.exe -m streamlit run app.py

# Run all tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Run one test
.\.venv\Scripts\python.exe -m unittest tests.test_app.PrototypeTests.test_login_and_local_sign_out -v
```

There is no build step. "missing ScriptRunContext" warnings in tests are harmless.

- Tests use fake clients and never contact Supabase. They **do not** check SQL, RLS,
  unique indexes, or email delivery. Say so when reporting results.
- `test_app.py` patches `database.supabase_client.get_supabase_client` and
  `admin_ui.get_supabase_admin_client`. Moving those functions or imports means
  updating the patches.
- `FakeClient.save_attendance` is a simple stand-in; it does not repeat the SQL rules.
- `FakeQuery` in `test_app.py` imitates RLS by hand. If you change a policy, update
  it too.
- `test_app.py` replaces the camera and `load_engine` with fakes; no test uses real faces.
- Registration uses `embed_single_face` (one strict photo). Group photos use
  `read_group_photo` and `match_group`, which matches each student to only one face.
  Reuse these for face attendance.
- `VOICE_THRESHOLD` and `MIN_SPEECH_TO_NOISE_DB` were chosen by measurement too. Do not add
  noise filtering before matching: it was measured and made results worse.
- `MATCH_THRESHOLD`, `MATCH_MARGIN`, and averaging over 3 photos were chosen by
  measurement (see `README.md`). Do not change them without measuring again with
  `scripts/check_face_accuracy.py`. If you change the model, change `MODEL_NAME` too.
  `MIN_NOSE_POSITION` (head turn) was measured the same way.
- Add focused tests for new behaviour in the existing files.
- Live tests need the user's permission. Label test data clearly and remove it.
- **Checked against live Supabase on 2026-12-30:** the schema, unique indexes, RLS for
  all three roles, login, disabled accounts, Admin create/edit/delete, User Management,
  and sign-up and reset codes. **Not checked:** email templates and real email delivery.
- `face_templates` and its RLS were checked on 2026-12-31 on a temporary local PostgreSQL
  server, **not** on live Supabase. The user confirmed registration and group matching
  with real photos.
- The attendance tables, RLS, and functions passed 49 checks on a temporary PostgreSQL 18
  server on 2026-12-31. The main rules and both attendance pages were also checked on live
  Supabase that day as Admin, Teacher, and Student, with made-up face data and no camera.
- `voice_templates`, its RLS and function, and upgrading an older database passed 18 checks
  on the temporary server. The roll call page was tested with the real engine and public
  voice recordings. On 2027-01-01, registration, roll call, and access rules were checked on
  live Supabase with made-up voice data. **Not checked:** a real microphone.
- Report totals and the faster attendance policies passed 32 checks on the temporary server
  with 800 students and 960,000 records. On 2027-01-01, access and results were also checked
  on live Supabase for every role with a small temporary class.

| Symptom | Likely cause |
|---|---|
| Login form is disabled | Supabase URL or key is missing |
| `42501` error | Wrong role, inactive account, or `schema.sql` not applied |
| Teacher or Student sees nothing | Their record is not linked, or has no class |
| Email has a link instead of a code | Supabase email template lacks `{{ .Token }}` |
| Attendance pages cannot load attendance | The latest `schema.sql` has not been run in Supabase |
| Face Registration cannot load face_templates | The latest `schema.sql` has not been run in Supabase |
| User Management shows a warning | Service-role key is missing |

## 12. Known issues and constraints

Fix these only when asked or when your task touches them. Remove each entry once fixed.

1. **An account without a profile row crashes at login.** `load_user_profile` in
   `auth.py` reads `result.data`, but `result` is `None` when no row exists. The
   test fake returns `data=None`, which hides this.
2. `list_records` has no pagination. Supabase returns at most 1,000 rows by default,
   so larger tables and dashboard counts would be cut short.
3. The Teacher dashboard's "Assigned subjects" counts every subject in the teacher's
   classes, including those taught by others. My Profile shows only their own.
4. `README.md` refers to `.streamlit/secrets.toml.example`, which does not exist.
   It also says no live credentials are configured, which may be out of date.

Constraints:

- A browser refresh signs the user out. Do not work around this insecurely.
- A subject can have only one attendance session per day.
- `school_today()` in `schema.sql` and `SCHOOL_TIME_ZONE` in `records_ui.py` must match.

## 13. Git guidelines

- The only branch is `main`, tracking `origin/main`. Commit messages are short
  descriptions such as "Added the database".
- Commit or push only when the user asks. Never force-push or rewrite history unasked.
- Run `git status` first and leave the user's unrelated changes alone.
- Never commit `.streamlit/secrets.toml`, `.env`, or `.venv/`.
- Never commit real student data. `.gitignore` blocks CSV and Excel files, database
  backups, and `data/`, `uploads/`, and `recordings/`; keep photos and audio there.

## 14. Modifying existing code

1. Read the whole function and search for everything that uses it.
2. Make the smallest change that fully solves the problem.
3. Keep function signatures, session-state keys, and widget keys stable, or update
   every use, including tests.
4. Keep code, `schema.sql`, tests, and docs consistent.
5. Report unrelated problems instead of fixing them silently.

## 15. Adding a feature

1. Confirm scope with the user if anything is unclear.
2. If data is needed, add the table and RLS policies to `schema.sql` and give the
   user the SQL to run.
3. Add data access to `database/queries.py`.
4. Add the page, reusing existing helpers. Start a new module if it is a separate
   area, such as attendance.
5. For a new page, update `ROLE_PAGES` **and** the routing in `app.py`. If you
   replace a placeholder, also remove it from `PAGE_RENDERERS` in `ui.py`.
6. Check it as Admin, Teacher, and Student, including with no data.
7. Add tests, run the full suite, then update this file and `README.md`.

New reports should use `attendance_summary`, `attendance_details`, and
`attendance_student_totals` instead of new tables. Let the database add up large ranges.

## 16. Keeping this file current

Update `AGENTS.md` in the same piece of work whenever you change the stack,
structure, schema, roles, commands, conventions, or a feature's status, or when you
find or fix a known issue. Change the date at the top, edit the existing section
rather than adding a changelog, and document only what you have checked.

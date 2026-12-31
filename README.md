# SmartAttend AI

Attendance for schools and colleges, by class photo, by voice, or by hand. The AI only
**suggests** who is present; the teacher always decides.

<!-- After deploying, add: **[Live demo](https://YOUR-APP.streamlit.app)** and **[Video](LINK)** -->
<!-- Add screenshots of the demo site (invented people only) to docs/screenshots/ and show them here. -->

## Highlights

- **Photo attendance:** finds every face in a class photo and suggests who is present,
  counting each student once.
- **Voice roll call:** checks that the student who answers is the one who was called, and
  spots a classmate answering for them.
- **Private by design:** photos and audio are never saved. Only encrypted numbers are
  stored, after consent, and no face or voice data goes to an outside AI service.
- **Access rules in the database:** Admins, teachers, and students each see only what they
  should, enforced by PostgreSQL row-level security rather than by hiding pages.
- **Reliable records:** each session saves completely or not at all, corrections are logged,
  and two people cannot overwrite each other.
- **Reports:** trends, class comparison, low attendance, and CSV downloads.

## How it works

```mermaid
flowchart LR
    U[Browser: camera and microphone] --> S[Streamlit app]
    S --> F[Face engine: OpenCV YuNet and SFace]
    S --> V[Voice engine: Silero and CAM++]
    F --> R[Suggestions]
    V --> R
    R --> T{Teacher checks}
    T --> D[(Supabase PostgreSQL with row-level security)]
    S -- encrypted templates --> D
    D --> P[Records and reports]
```

**Built with:** Python, Streamlit, Supabase (PostgreSQL and Auth), OpenCV, sherpa-onnx,
pandas, Altair, and `unittest`.

## Measured results

| What was measured | Result |
|---|---|
| Faces recognised, simulated groups of 40 (public LFW dataset) | 99.6%, with no mix-ups |
| Voices matched, quiet 3-second answer, class of 36 (public LibriSpeech dataset) | 97%, with 0.1% of wrong people accepted |
| 30 days of sessions among 960,000 simulated records | 17 seconds before tuning the access rules, 0.5 after |

These are public recordings and photos, not a real classroom, where results will be lower.
Details and limits are in [Face registration](#face-registration) and
[Voice registration](#voice-registration).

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
   students, subjects, face and voice templates, attendance, foreign keys, and row-level security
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

8. For **Face Registration** and **Voice Registration**, create the encryption key once, then restart the app:

   ```powershell
   .\.venv\Scripts\python.exe scripts\create_face_key.py
   ```

   It adds `[face] encryption_key` to `.streamlit/secrets.toml` without displaying it.
   `FACE_ENCRYPTION_KEY` in the environment also works. Keep a private backup: if the
   key is lost, every student must register their face and voice again.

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

- **voice_templates**: the same for voices, with separate consent. Audio is never stored.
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
- Admin voice registration, with the same rules as faces.
- Face and voice attendance for teachers and Admins, with a teacher check before saving.
- Attendance records by session or student, with a log of corrections for Admins.
- Reports with trends, class and subject comparison, low attendance, and CSV downloads.
- Today's attendance and recent sessions on the dashboard.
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

## Voice registration

An Admin records consent, then 3 sentences of about 4 seconds, in any language. The app
keeps only the parts with speech, turns each into 192 numbers, encrypts them, and saves
them. Everything runs on the computer running the app. The first use downloads two models
(about 29 MB): CAM++ for voices (Apache 2.0) and Silero for finding speech (MIT).

An answer matches when its similarity to the student's 3 recordings is at least 0.42 and
no classmate is closer. This was measured on the public LibriSpeech dataset, with 36
speakers as a class and 35 strangers:

| 3-second answer | Matched | Asked to retry | Someone else accepted |
|---|---|---|---|
| Quiet room | 97% | 0% | 0.10% |
| Fan noise | 95% | 1% | 0.06% |
| Some chatter (10 dB) | 94% | 1% | 0.03% |
| Loud chatter (5 dB) | 88% | 2% | 0.05% |
| Chatter as loud as the answer | 53% | 13% | 0.07% |

LibriSpeech is adults reading clearly in English, so expect lower results in a classroom.
Filtering noise before matching was also tested. It made matching worse every time, so the
app cuts out silence and rejects very noisy recordings instead.

Known limits: it checks who is speaking, not what they say, and a recording of the student
can fool it. Browsers only allow the microphone on `localhost` or over HTTPS.

## Taking attendance

1. Open **Face Attendance** and choose the class and subject.
2. Photograph the class, or upload one or more photos. Recognised students are suggested
   as Present, and each is counted once. Photos are never saved.
3. Check the names, then choose a status for everyone else. Nobody is marked absent
   automatically, and nothing is saved until every student has a status.
4. Click **Save attendance**.

**Voice Attendance** calls the students who have no status yet, one at a time. The student
answers with a full sentence, such as "Present, my name is Sita". A match suggests Present;
otherwise try again, choose a status, or skip. Both pages share one unsaved list, so it is
quickest to take photos first and use voice only for students the photos missed.

It also works by hand, without photos or voice. The database enforces these rules:

- A teacher can take attendance for subjects they teach and for a class they lead.
- Teachers can save or correct only today's attendance. Admins can also use past dates.
- Corrections are logged with who made them. If two people save the same session, the
  second is told instead of overwriting the first.
- Classes and subjects with saved attendance cannot be deleted. Deleting a student also
  deletes their attendance. Admins can delete a session in **Attendance Records**.

"Today" uses Nepal time. For another place, change `school_today()` in
`supabase/schema.sql` and `SCHOOL_TIME_ZONE` in `records_ui.py`. A subject can have only
one session per day.

## Reports

**Reports & Analytics** can be filtered by date, class, and subject. Admins see everything,
teachers see the subjects they take attendance for, and students see only themselves.

- **Attendance %** = (Present + Late) / (Present + Late + Absent). Excused is left out, so
  approved leave does not lower anyone's percentage.
- The trend shows one point per day, or per week (from Sunday) for more than 45 days.
- **Low attendance** starts at 75%, which can be changed on the page. Students are listed
  only after 5 sessions, not counting Excused.
- CSV downloads contain student names. Keep them private.

## Demo site

The public demo uses a **separate** Supabase project filled with invented people.

1. Create a new Supabase project and run `supabase/schema.sql` in its SQL Editor.
2. Put its URL, publishable key, and secret key in `.streamlit/secrets-demo.toml`, using the
   same layout as `secrets.toml`.
3. Fill it with invented data:

   ```powershell
   .\.venv\Scripts\python.exe -m scripts.seed_demo
   ```

   The script stops if the keys belong to your real project, or if the project holds
   anything that is not demo data.
4. On [Streamlit Community Cloud](https://share.streamlit.io), deploy `app.py` with Python
   3.13 and paste `.streamlit/secrets-demo-hosted.toml` into **Secrets**. It leaves out the
   secret key on purpose, so User Management is switched off there.

Visitors get **Try as Teacher** and **Try as Student** buttons. The Admin login stays private
in `.streamlit/secrets-demo-admin.toml`. Run the script again to add recent days, or with
`--reset` to undo what visitors changed.

## Validate

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests use a fake Supabase client to cover role-specific page behavior, academic
record validation and CRUD requests, and the existing authentication flow. No
live Supabase credentials are present in this repository environment, so these
tests do not verify a real project connection or execute the SQL policies. Apply
the schema and sign in with a configured project to validate live RLS and CRUD.

-- SmartAttend account and role setup.
-- Run in the Supabase SQL Editor. Supabase Auth stores accounts and passwords.

-- 1. One app profile per Supabase Auth account.
create table if not exists public.profiles (
    id uuid primary key references auth.users (id) on delete cascade,
    full_name text not null,
    role text not null default 'Student'
        check (role in ('Admin', 'Teacher', 'Student')),
    is_active boolean not null default true,
    created_at timestamptz not null default now()
);

alter table public.profiles
    add column if not exists is_active boolean not null default true;

-- 2. New public signups always get a Student profile.
create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
    insert into public.profiles (id, full_name, role)
    values (
        new.id,
        coalesce(
            nullif(btrim(new.raw_user_meta_data ->> 'full_name'), ''),
            nullif(split_part(coalesce(new.email, ''), '@', 1), ''),
            'Student'
        ),
        'Student'
    );
    return new;
end;
$$;

revoke execute on function public.handle_new_user() from public, anon, authenticated;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
    after insert on auth.users
    for each row execute procedure public.handle_new_user();

-- 3. Give signed-in users read access only to their own profile.
alter table public.profiles enable row level security;
revoke all on table public.profiles from public, anon, authenticated;
grant select on table public.profiles to authenticated;

drop policy if exists "Users read their own profile" on public.profiles;
drop policy if exists "Users can read their own profile" on public.profiles;
create policy "Users read their own profile"
    on public.profiles
    for select
    to authenticated
    using ((select auth.uid()) = id);

-- 4. A trusted database helper lets active Admins read profiles.
create or replace function public.is_active_admin()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.profiles
        where id = (select auth.uid())
          and role = 'Admin'
          and is_active
    );
$$;

revoke execute on function public.is_active_admin() from public, anon;
grant execute on function public.is_active_admin() to authenticated;

drop policy if exists "Admins read all profiles" on public.profiles;
create policy "Admins read all profiles"
    on public.profiles
    for select
    to authenticated
    using ((select public.is_active_admin()));

-- 5. Only an active Admin can change another user's role.
-- The lock prevents two concurrent role changes from removing the last Admin.
create or replace function public.admin_set_profile_role(
    target_user_id uuid,
    new_role text
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
    if (select auth.uid()) is null then
        raise exception 'Sign-in is required'
            using errcode = '42501';
    end if;

    lock table public.profiles in share row exclusive mode;

    if not (select public.is_active_admin()) then
        raise exception 'Only an active Admin can change account roles'
            using errcode = '42501';
    end if;

    if new_role is null or new_role not in ('Admin', 'Teacher', 'Student') then
        raise exception 'Invalid account role'
            using errcode = '22023';
    end if;

    if target_user_id = (select auth.uid()) then
        raise exception 'Admins cannot change their own role'
            using errcode = '42501';
    end if;

    if new_role <> 'Admin'
       and exists (
           select 1 from public.profiles
           where id = target_user_id and role = 'Admin' and is_active
       )
       and (
           select count(*) from public.profiles
           where role = 'Admin' and is_active
       ) <= 1 then
        raise exception 'The last active Admin cannot be demoted'
            using errcode = '23514';
    end if;

    update public.profiles
    set role = new_role
    where id = target_user_id;

    if not found then
        raise exception 'Account profile not found'
            using errcode = 'P0002';
    end if;
end;
$$;

-- 6. App access can be blocked immediately; the Python server also bans
-- sign-in through Supabase Auth when an Admin disables an account.
create or replace function public.admin_set_profile_active(
    target_user_id uuid,
    new_is_active boolean
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
    if (select auth.uid()) is null then
        raise exception 'Sign-in is required'
            using errcode = '42501';
    end if;

    lock table public.profiles in share row exclusive mode;

    if not (select public.is_active_admin()) then
        raise exception 'Only an active Admin can change account status'
            using errcode = '42501';
    end if;

    if target_user_id = (select auth.uid()) then
        raise exception 'Admins cannot disable their own account'
            using errcode = '42501';
    end if;

    if not new_is_active
       and exists (
           select 1 from public.profiles
           where id = target_user_id and role = 'Admin' and is_active
       )
       and (
           select count(*) from public.profiles
           where role = 'Admin' and is_active
       ) <= 1 then
        raise exception 'The last active Admin cannot be disabled'
            using errcode = '23514';
    end if;

    update public.profiles
    set is_active = new_is_active
    where id = target_user_id;

    if not found then
        raise exception 'Account profile not found'
            using errcode = 'P0002';
    end if;
end;
$$;

revoke execute on function public.admin_set_profile_role(uuid, text) from public, anon;
revoke execute on function public.admin_set_profile_active(uuid, boolean) from public, anon;
grant execute on function public.admin_set_profile_role(uuid, text) to authenticated;
grant execute on function public.admin_set_profile_active(uuid, boolean) to authenticated;

-- 7. Academic records. A class section is a value on the class, not a separate table.
create table if not exists public.teachers (
    id uuid primary key default gen_random_uuid(),
    profile_id uuid unique references public.profiles (id) on delete set null,
    employee_number text not null,
    full_name text not null,
    email text,
    phone text,
    created_at timestamptz not null default now()
);

create table if not exists public.classes (
    id uuid primary key default gen_random_uuid(),
    class_name text not null,
    grade_level text not null,
    section text not null default '',
    room text,
    description text,
    class_teacher_id uuid references public.teachers (id) on delete set null,
    created_at timestamptz not null default now()
);

create table if not exists public.students (
    id uuid primary key default gen_random_uuid(),
    profile_id uuid unique references public.profiles (id) on delete set null,
    student_number text not null,
    full_name text not null,
    email text,
    phone text,
    class_id uuid references public.classes (id) on delete set null,
    roll_number text,
    enrollment_date date not null default current_date,
    created_at timestamptz not null default now()
);

create table if not exists public.subjects (
    id uuid primary key default gen_random_uuid(),
    class_id uuid not null references public.classes (id) on delete cascade,
    teacher_id uuid references public.teachers (id) on delete set null,
    subject_name text not null,
    subject_code text,
    description text,
    created_at timestamptz not null default now()
);

create unique index if not exists teachers_employee_number_case_insensitive
    on public.teachers (lower(employee_number));
create unique index if not exists teachers_email_case_insensitive
    on public.teachers (lower(email))
    where email is not null;
create unique index if not exists classes_class_name_case_insensitive
    on public.classes (lower(class_name));
create unique index if not exists students_student_number_case_insensitive
    on public.students (lower(student_number));
create unique index if not exists students_email_case_insensitive
    on public.students (lower(email))
    where email is not null;
create unique index if not exists students_class_roll_number_case_insensitive
    on public.students (class_id, lower(roll_number))
    where class_id is not null and roll_number is not null;
create unique index if not exists subjects_class_name_case_insensitive
    on public.subjects (class_id, lower(subject_name));
create unique index if not exists subjects_class_code_case_insensitive
    on public.subjects (class_id, lower(subject_code))
    where subject_code is not null;

alter table public.teachers enable row level security;
alter table public.classes enable row level security;
alter table public.students enable row level security;
alter table public.subjects enable row level security;

revoke all on table public.teachers, public.classes, public.students, public.subjects
    from public, anon, authenticated;
grant select, insert, update, delete
    on table public.teachers, public.classes, public.students, public.subjects
    to authenticated;

create or replace function public.is_active_teacher()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.profiles
        where id = (select auth.uid())
          and role = 'Teacher'
          and is_active
    );
$$;

create or replace function public.is_active_student()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.profiles
        where id = (select auth.uid())
          and role = 'Student'
          and is_active
    );
$$;

create or replace function public.is_teacher_assigned_to_class(target_class_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.teachers teacher
        join public.profiles profile on profile.id = teacher.profile_id
        where profile.id = (select auth.uid())
          and profile.role = 'Teacher'
          and profile.is_active
          and (
              exists (
                  select 1
                  from public.classes assigned_class
                  where assigned_class.id = target_class_id
                    and assigned_class.class_teacher_id = teacher.id
              )
              or exists (
                  select 1
                  from public.subjects assigned_subject
                  where assigned_subject.class_id = target_class_id
                    and assigned_subject.teacher_id = teacher.id
              )
          )
    );
$$;

create or replace function public.is_student_enrolled_in_class(target_class_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.students student
        join public.profiles profile on profile.id = student.profile_id
        where profile.id = (select auth.uid())
          and profile.role = 'Student'
          and profile.is_active
          and student.class_id = target_class_id
    );
$$;

revoke execute on function public.is_active_teacher() from public, anon;
revoke execute on function public.is_active_student() from public, anon;
revoke execute on function public.is_teacher_assigned_to_class(uuid) from public, anon;
revoke execute on function public.is_student_enrolled_in_class(uuid) from public, anon;
grant execute on function public.is_active_teacher() to authenticated;
grant execute on function public.is_active_student() to authenticated;
grant execute on function public.is_teacher_assigned_to_class(uuid) to authenticated;
grant execute on function public.is_student_enrolled_in_class(uuid) to authenticated;

drop policy if exists "Admins manage teachers" on public.teachers;
create policy "Admins manage teachers"
    on public.teachers
    for all
    to authenticated
    using ((select public.is_active_admin()))
    with check ((select public.is_active_admin()));

drop policy if exists "Teachers read their own record" on public.teachers;
create policy "Teachers read their own record"
    on public.teachers
    for select
    to authenticated
    using (
        profile_id = (select auth.uid())
        and (select public.is_active_teacher())
    );

drop policy if exists "Admins manage classes" on public.classes;
create policy "Admins manage classes"
    on public.classes
    for all
    to authenticated
    using ((select public.is_active_admin()))
    with check ((select public.is_active_admin()));

drop policy if exists "Teachers read assigned classes" on public.classes;
create policy "Teachers read assigned classes"
    on public.classes
    for select
    to authenticated
    using ((select public.is_teacher_assigned_to_class(id)));

drop policy if exists "Students read their class" on public.classes;
create policy "Students read their class"
    on public.classes
    for select
    to authenticated
    using ((select public.is_student_enrolled_in_class(id)));

drop policy if exists "Admins manage students" on public.students;
create policy "Admins manage students"
    on public.students
    for all
    to authenticated
    using ((select public.is_active_admin()))
    with check ((select public.is_active_admin()));

drop policy if exists "Teachers read assigned students" on public.students;
create policy "Teachers read assigned students"
    on public.students
    for select
    to authenticated
    using ((select public.is_teacher_assigned_to_class(class_id)));

drop policy if exists "Students read their own record" on public.students;
create policy "Students read their own record"
    on public.students
    for select
    to authenticated
    using (
        profile_id = (select auth.uid())
        and (select public.is_active_student())
    );

drop policy if exists "Admins manage subjects" on public.subjects;
create policy "Admins manage subjects"
    on public.subjects
    for all
    to authenticated
    using ((select public.is_active_admin()))
    with check ((select public.is_active_admin()));

drop policy if exists "Teachers read assigned subjects" on public.subjects;
create policy "Teachers read assigned subjects"
    on public.subjects
    for select
    to authenticated
    using ((select public.is_teacher_assigned_to_class(class_id)));

drop policy if exists "Students read their subjects" on public.subjects;
create policy "Students read their subjects"
    on public.subjects
    for select
    to authenticated
    using ((select public.is_student_enrolled_in_class(class_id)));

-- 8. Face templates: encrypted face numbers, never photos. The app encrypts them
-- before saving, and only an active Admin can read or change them.
create table if not exists public.face_templates (
    id uuid primary key default gen_random_uuid(),
    student_id uuid not null unique references public.students (id) on delete cascade,
    encrypted_template text not null,
    model_name text not null,
    photo_count smallint not null check (photo_count > 0),
    consent_given_by text not null
        check (consent_given_by in ('Student', 'Parent or guardian')),
    consent_at timestamptz not null default now(),
    registered_by uuid references public.profiles (id) on delete set null,
    created_at timestamptz not null default now()
);

alter table public.face_templates enable row level security;
revoke all on table public.face_templates from public, anon, authenticated;
grant select, insert, update, delete on table public.face_templates to authenticated;

drop policy if exists "Admins manage face templates" on public.face_templates;
create policy "Admins manage face templates"
    on public.face_templates
    for all
    to authenticated
    using ((select public.is_active_admin()))
    with check (
        (select public.is_active_admin())
        and registered_by = (select auth.uid())
    );

-- 9. Attendance. One session per subject per day, and one record per student in it.
-- Classes and subjects with attendance cannot be deleted; deleting a student
-- deletes their attendance.
create table if not exists public.attendance_sessions (
    id uuid primary key default gen_random_uuid(),
    class_id uuid not null references public.classes (id),
    subject_id uuid not null references public.subjects (id),
    session_date date not null,
    version integer not null default 1,
    taken_by uuid references public.profiles (id) on delete set null,
    created_at timestamptz not null default now(),
    updated_by uuid references public.profiles (id) on delete set null,
    updated_at timestamptz not null default now(),
    unique (subject_id, session_date)
);

create table if not exists public.attendance_records (
    id uuid primary key default gen_random_uuid(),
    session_id uuid not null references public.attendance_sessions (id) on delete cascade,
    student_id uuid not null references public.students (id) on delete cascade,
    status text not null check (status in ('Present', 'Late', 'Absent', 'Excused')),
    method text not null,
    unique (session_id, student_id)
);

-- Set separately so that a database created before voice attendance is updated too.
alter table public.attendance_records
    drop constraint if exists attendance_records_method_check;
alter table public.attendance_records
    add constraint attendance_records_method_check
    check (method in ('Face', 'Voice', 'Manual'));

create table if not exists public.attendance_changes (
    id uuid primary key default gen_random_uuid(),
    session_id uuid not null references public.attendance_sessions (id) on delete cascade,
    student_id uuid not null references public.students (id) on delete cascade,
    old_status text,
    new_status text not null,
    changed_by uuid references public.profiles (id) on delete set null,
    changed_at timestamptz not null default now()
);

create index if not exists attendance_sessions_class on public.attendance_sessions (class_id);
create index if not exists attendance_records_student on public.attendance_records (student_id);
create index if not exists attendance_changes_session on public.attendance_changes (session_id);

-- The school's current date. Change the time zone here if the school is elsewhere.
create or replace function public.school_today()
returns date
language sql
stable
set search_path = ''
as $$
    select (now() at time zone 'Asia/Kathmandu')::date;
$$;

-- An active Admin, the subject's teacher, or the class teacher.
create or replace function public.can_take_attendance(target_subject_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select public.is_active_admin() or exists (
        select 1
        from public.subjects subject
        join public.classes class on class.id = subject.class_id
        join public.teachers teacher
            on teacher.id in (subject.teacher_id, class.class_teacher_id)
        join public.profiles profile on profile.id = teacher.profile_id
        where subject.id = target_subject_id
          and profile.id = (select auth.uid())
          and profile.role = 'Teacher'
          and profile.is_active
    );
$$;

-- The next three functions return everything the current user may see. Policies use them
-- as "id in (select ...)", which PostgreSQL works out once per query. Calling a function
-- for every record instead made a full school year take many seconds.
create or replace function public.staff_subject_ids()
returns setof uuid
language sql
stable
security definer
set search_path = ''
as $$
    select subject.id
    from public.subjects subject
    where public.can_take_attendance(subject.id);
$$;

create or replace function public.own_student_ids()
returns setof uuid
language sql
stable
security definer
set search_path = ''
as $$
    select student.id
    from public.students student
    where student.profile_id = (select auth.uid())
      and public.is_active_student();
$$;

create or replace function public.own_attendance_session_ids()
returns setof uuid
language sql
stable
security definer
set search_path = ''
as $$
    select record.session_id
    from public.attendance_records record
    where record.student_id in (select public.own_student_ids());
$$;

-- Encrypted templates for one subject's class. The app decrypts them to match faces;
-- without the app's key they are unreadable.
create or replace function public.attendance_face_templates(
    target_subject_id uuid,
    target_model text
)
returns table (student_id uuid, encrypted_template text)
language sql
stable
security definer
set search_path = ''
as $$
    select face.student_id, face.encrypted_template
    from public.face_templates face
    join public.students student on student.id = face.student_id
    join public.subjects subject on subject.class_id = student.class_id
    where subject.id = target_subject_id
      and face.model_name = target_model
      and public.can_take_attendance(target_subject_id);
$$;

-- Saves a whole session at once, or nothing. Pass version 0 for a new session.
-- Error codes: 42501 not allowed, SA409 saved by someone else, SA422 class list changed.
create or replace function public.save_attendance(
    target_subject_id uuid,
    target_date date,
    expected_version integer,
    entries jsonb
)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    today date := public.school_today();
    target_class_id uuid;
    saved public.attendance_sessions;
    is_new boolean;
begin
    if not public.can_take_attendance(target_subject_id) then
        raise exception 'You cannot take attendance for this subject'
            using errcode = '42501';
    end if;
    if target_date is null or target_date > today then
        raise exception 'Attendance cannot be saved for a future date'
            using errcode = '22023';
    end if;
    if target_date <> today and not public.is_active_admin() then
        raise exception 'Only an Admin can change attendance after the day has ended'
            using errcode = '42501';
    end if;

    select class_id into target_class_id
    from public.subjects
    where id = target_subject_id;
    if not found then
        raise exception 'Subject not found' using errcode = 'P0002';
    end if;

    -- Two people saving the same session wait for each other here.
    perform pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(target_subject_id::text || target_date::text, 0)
    );
    select * into saved
    from public.attendance_sessions
    where subject_id = target_subject_id and session_date = target_date;
    is_new := not found;
    if coalesce(saved.version, 0) <> coalesce(expected_version, 0) then
        raise exception 'This attendance was already saved by someone else'
            using errcode = 'SA409';
    end if;

    if pg_catalog.jsonb_typeof(entries) is distinct from 'array'
       or pg_catalog.jsonb_array_length(entries) = 0
       or exists (
           select 1 from pg_catalog.jsonb_to_recordset(entries) as entry(student_id uuid)
           group by entry.student_id having count(*) > 1
       ) then
        raise exception 'Send each student exactly once' using errcode = '22023';
    end if;

    -- Everyone sent must belong to the class or already be in the session.
    if exists (
        select 1 from pg_catalog.jsonb_to_recordset(entries) as entry(student_id uuid)
        where not exists (
            select 1 from public.students student
            where student.id = entry.student_id and student.class_id = target_class_id
        ) and not exists (
            select 1 from public.attendance_records record
            where record.session_id = saved.id and record.student_id = entry.student_id
        )
    ) or exists (
        -- Nobody may be left out: the class for a new session, or those already saved.
        select expected.student_id
        from (
            select student.id as student_id
            from public.students student
            where is_new and student.class_id = target_class_id
            union all
            select record.student_id
            from public.attendance_records record
            where record.session_id = saved.id
        ) expected
        where expected.student_id not in (
            select entry.student_id
            from pg_catalog.jsonb_to_recordset(entries) as entry(student_id uuid)
            where entry.student_id is not null
        )
    ) then
        raise exception 'The class list has changed' using errcode = 'SA422';
    end if;

    if is_new then
        insert into public.attendance_sessions
            (class_id, subject_id, session_date, taken_by, updated_by)
        values
            (target_class_id, target_subject_id, target_date, auth.uid(), auth.uid())
        returning * into saved;
    else
        update public.attendance_sessions
        set version = version + 1, updated_by = auth.uid(), updated_at = now()
        where id = saved.id
        returning * into saved;

        insert into public.attendance_changes
            (session_id, student_id, old_status, new_status, changed_by)
        select saved.id, entry.student_id, record.status, entry.status, auth.uid()
        from pg_catalog.jsonb_to_recordset(entries) as entry(student_id uuid, status text)
        left join public.attendance_records record
            on record.session_id = saved.id and record.student_id = entry.student_id
        where record.status is distinct from entry.status;
    end if;

    insert into public.attendance_records as record (session_id, student_id, status, method)
    select saved.id, entry.student_id, entry.status, entry.method
    from pg_catalog.jsonb_to_recordset(entries)
        as entry(student_id uuid, status text, method text)
    on conflict (session_id, student_id) do update
    set status = excluded.status, method = excluded.method
    where record.status <> excluded.status;

    return saved.version;
end;
$$;

revoke execute on function public.school_today() from public, anon;
revoke execute on function public.can_take_attendance(uuid) from public, anon;
revoke execute on function public.staff_subject_ids() from public, anon;
revoke execute on function public.own_student_ids() from public, anon;
revoke execute on function public.own_attendance_session_ids() from public, anon;
revoke execute on function public.attendance_face_templates(uuid, text) from public, anon;
revoke execute on function public.save_attendance(uuid, date, integer, jsonb) from public, anon;
grant execute on function public.school_today() to authenticated;
grant execute on function public.can_take_attendance(uuid) to authenticated;
grant execute on function public.staff_subject_ids() to authenticated;
grant execute on function public.own_student_ids() to authenticated;
grant execute on function public.own_attendance_session_ids() to authenticated;
grant execute on function public.attendance_face_templates(uuid, text) to authenticated;
grant execute on function public.save_attendance(uuid, date, integer, jsonb) to authenticated;

-- Nobody writes these tables directly; save_attendance does. Admins may delete a session.
alter table public.attendance_sessions enable row level security;
alter table public.attendance_records enable row level security;
alter table public.attendance_changes enable row level security;
revoke all on table public.attendance_sessions, public.attendance_records,
    public.attendance_changes from public, anon, authenticated;
grant select on table public.attendance_sessions, public.attendance_records,
    public.attendance_changes to authenticated;
grant delete on table public.attendance_sessions to authenticated;

drop policy if exists "Staff read attendance sessions" on public.attendance_sessions;
create policy "Staff read attendance sessions"
    on public.attendance_sessions
    for select
    to authenticated
    using (subject_id in (select public.staff_subject_ids()));

drop policy if exists "Students read their attendance sessions" on public.attendance_sessions;
create policy "Students read their attendance sessions"
    on public.attendance_sessions
    for select
    to authenticated
    using (id in (select public.own_attendance_session_ids()));

drop policy if exists "Admins delete attendance sessions" on public.attendance_sessions;
create policy "Admins delete attendance sessions"
    on public.attendance_sessions
    for delete
    to authenticated
    using ((select public.is_active_admin()));

drop policy if exists "Staff read attendance records" on public.attendance_records;
create policy "Staff read attendance records"
    on public.attendance_records
    for select
    to authenticated
    using (
        session_id in (
            select session.id
            from public.attendance_sessions session
            where session.subject_id in (select public.staff_subject_ids())
        )
    );

drop policy if exists "Students read their attendance records" on public.attendance_records;
create policy "Students read their attendance records"
    on public.attendance_records
    for select
    to authenticated
    using (student_id in (select public.own_student_ids()));

-- Replaced by the functions above. Remove them from databases that still have them.
drop function if exists public.can_view_attendance_session(uuid);
drop function if exists public.has_own_attendance_record(uuid);
drop function if exists public.is_own_student_record(uuid);

drop policy if exists "Admins read attendance changes" on public.attendance_changes;
create policy "Admins read attendance changes"
    on public.attendance_changes
    for select
    to authenticated
    using ((select public.is_active_admin()));

-- These views follow the RLS rules of the person reading them (security_invoker).
create or replace view public.attendance_summary
with (security_invoker = true) as
select
    session.id, session.class_id, session.subject_id, session.session_date,
    session.version, session.taken_by, session.updated_by, session.updated_at,
    count(*) filter (where record.status = 'Present') as present,
    count(*) filter (where record.status = 'Late') as late,
    count(*) filter (where record.status = 'Absent') as absent,
    count(*) filter (where record.status = 'Excused') as excused
from public.attendance_sessions session
left join public.attendance_records record on record.session_id = session.id
group by session.id;

create or replace view public.attendance_details
with (security_invoker = true) as
select
    record.id, record.session_id, record.student_id, record.status, record.method,
    session.class_id, session.subject_id, session.session_date
from public.attendance_records record
join public.attendance_sessions session on session.id = record.session_id;

revoke all on table public.attendance_summary, public.attendance_details
    from public, anon, authenticated;
grant select on table public.attendance_summary, public.attendance_details to authenticated;

-- 10. Voice templates: encrypted voice numbers, never audio. Same rules as faces.
create table if not exists public.voice_templates (
    id uuid primary key default gen_random_uuid(),
    student_id uuid not null unique references public.students (id) on delete cascade,
    encrypted_template text not null,
    model_name text not null,
    recording_count smallint not null check (recording_count > 0),
    consent_given_by text not null
        check (consent_given_by in ('Student', 'Parent or guardian')),
    consent_at timestamptz not null default now(),
    registered_by uuid references public.profiles (id) on delete set null,
    created_at timestamptz not null default now()
);

alter table public.voice_templates enable row level security;
revoke all on table public.voice_templates from public, anon, authenticated;
grant select, insert, update, delete on table public.voice_templates to authenticated;

drop policy if exists "Admins manage voice templates" on public.voice_templates;
create policy "Admins manage voice templates"
    on public.voice_templates
    for all
    to authenticated
    using ((select public.is_active_admin()))
    with check (
        (select public.is_active_admin())
        and registered_by = (select auth.uid())
    );

-- Encrypted voice templates for one subject's class, like attendance_face_templates.
create or replace function public.attendance_voice_templates(
    target_subject_id uuid,
    target_model text
)
returns table (student_id uuid, encrypted_template text)
language sql
stable
security definer
set search_path = ''
as $$
    select voice.student_id, voice.encrypted_template
    from public.voice_templates voice
    join public.students student on student.id = voice.student_id
    join public.subjects subject on subject.class_id = student.class_id
    where subject.id = target_subject_id
      and voice.model_name = target_model
      and public.can_take_attendance(target_subject_id);
$$;

revoke execute on function public.attendance_voice_templates(uuid, text) from public, anon;
grant execute on function public.attendance_voice_templates(uuid, text) to authenticated;

-- 11. Attendance totals per student, for reports. The database adds them up because a
-- school year has too many records to load into a page. Staff get the subjects they may
-- take attendance for; a student gets only their own totals.
create or replace function public.attendance_student_totals(
    start_date date,
    end_date date,
    target_class_id uuid default null,
    target_subject_id uuid default null
)
returns table (
    student_id uuid,
    present bigint,
    late bigint,
    absent bigint,
    excused bigint
)
language sql
stable
security definer
set search_path = ''
as $$
    select
        record.student_id,
        count(*) filter (where record.status = 'Present'),
        count(*) filter (where record.status = 'Late'),
        count(*) filter (where record.status = 'Absent'),
        count(*) filter (where record.status = 'Excused')
    from public.attendance_sessions session
    join public.attendance_records record on record.session_id = session.id
    where session.session_date between start_date and end_date
      and (target_class_id is null or session.class_id = target_class_id)
      and (target_subject_id is null or session.subject_id = target_subject_id)
      and (
          session.subject_id in (select public.staff_subject_ids())
          or record.student_id in (select public.own_student_ids())
      )
    group by record.student_id
    order by record.student_id;
$$;

revoke execute on function public.attendance_student_totals(date, date, uuid, uuid)
    from public, anon;
grant execute on function public.attendance_student_totals(date, date, uuid, uuid)
    to authenticated;

-- First Admin bootstrap: run manually in the trusted Supabase SQL Editor
-- after that person has registered and verified their email.
-- update public.profiles
-- set role = 'Admin'
-- where id = (
--     select id from auth.users
--     where lower(email) = lower('admin@example.edu')
-- );
--
-- This trusted SQL Editor update is intentionally separate from public signup.

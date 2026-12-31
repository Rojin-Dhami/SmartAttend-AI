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
--
-- Future attendance records can reference students.id, classes.id, and subjects.id.
-- Attendance recording is intentionally not included.

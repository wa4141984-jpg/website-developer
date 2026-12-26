# University Student Attendance Management System (USAMS)

Python + Streamlit + Supabase. No AI API key is needed.

## How it works (architecture)

Staff browser -> Streamlit app (`app.py`, runs on the server) -> Supabase (PostgreSQL).

- Only the server holds the database key. The browser never receives it.
- Row Level Security is on with no public policies, so the public key can read and change nothing.
- **Admin** can use every page. **Teacher** can mark attendance and view dashboard and reports
  (all departments). A teacher can correct only sessions they marked.
- Tables: `departments` -> `classes` (semester + section) -> `students`;
  `class_subjects` links classes to `subjects`;
  `attendance_sessions` -> `attendance_records` (one per student per session).

## 1-2. Create a Supabase account and project

Go to supabase.com, sign up, click **New project**, choose a name, a database password and a region.

## 3. Create the tables

Open **SQL Editor**, paste all of this, and click **Run** (run it once).

```sql
create table departments (
  id bigint generated always as identity primary key,
  name text not null unique check (char_length(name) between 2 and 100),
  created_at timestamptz not null default now()
);
create table classes (
  id bigint generated always as identity primary key,
  department_id bigint not null references departments(id),
  semester int not null check (semester between 1 and 12),
  section text not null,
  created_at timestamptz not null default now(),
  unique (department_id, semester, section)
);
create table subjects (
  id bigint generated always as identity primary key,
  code text not null unique,
  name text not null,
  created_at timestamptz not null default now()
);
create table class_subjects (
  class_id bigint not null references classes(id) on delete cascade,
  subject_id bigint not null references subjects(id) on delete cascade,
  primary key (class_id, subject_id)
);
create table students (
  id bigint generated always as identity primary key,
  roll_no text not null unique,
  full_name text not null,
  class_id bigint not null references classes(id),
  email text,
  is_active boolean not null default true,
  created_at timestamptz not null default now()
);
create table attendance_sessions (
  id bigint generated always as identity primary key,
  class_id bigint not null,
  subject_id bigint not null,
  session_date date not null,
  session_no int not null default 1 check (session_no between 1 and 10),
  marked_by text not null,
  updated_by text not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (class_id, subject_id) references class_subjects(class_id, subject_id),
  unique (class_id, subject_id, session_date, session_no)
);
create table attendance_records (
  id bigint generated always as identity primary key,
  session_id bigint not null references attendance_sessions(id) on delete cascade,
  student_id bigint not null references students(id),
  status text not null check (status in ('Present','Absent')),
  marked_by text not null,
  updated_at timestamptz not null default now(),
  unique (session_id, student_id)
);

create view attendance_view with (security_invoker = on) as
select r.id as record_id, r.session_id, r.student_id, r.status, r.marked_by,
       s.session_date, s.session_no, s.subject_id, c.department_id,
       d.name as department, c.semester, c.section,
       j.code || ' - ' || j.name as subject, t.roll_no, t.full_name
from attendance_records r
join attendance_sessions s on s.id = r.session_id
join classes c on c.id = s.class_id
join departments d on d.id = c.department_id
join subjects j on j.id = s.subject_id
join students t on t.id = r.student_id;

-- Saves a whole session in one transaction (all or nothing).
create function save_attendance(p_class_id bigint, p_subject_id bigint, p_date date,
  p_session_no int, p_user text, p_records jsonb)
returns bigint language plpgsql set search_path = public as $$
declare v_id bigint;
begin
  insert into attendance_sessions
    (class_id, subject_id, session_date, session_no, marked_by, updated_by)
  values (p_class_id, p_subject_id, p_date, p_session_no, p_user, p_user)
  on conflict (class_id, subject_id, session_date, session_no)
  do update set updated_by = p_user, updated_at = now()
  returning id into v_id;

  insert into attendance_records (session_id, student_id, status, marked_by)
  select v_id, x.student_id, x.status, p_user
  from jsonb_to_recordset(p_records) as x(student_id bigint, status text)
  on conflict (session_id, student_id)
  do update set status = excluded.status, marked_by = p_user, updated_at = now();
  return v_id;
end $$;

-- Permissions: only the server (secret key) can use the data.
alter table departments enable row level security;
alter table classes enable row level security;
alter table subjects enable row level security;
alter table class_subjects enable row level security;
alter table students enable row level security;
alter table attendance_sessions enable row level security;
alter table attendance_records enable row level security;
revoke all on all tables in schema public from anon, authenticated;
revoke execute on function save_attendance from public, anon, authenticated;
grant usage on schema public to service_role;
grant all on all tables in schema public to service_role;
grant usage, select on all sequences in schema public to service_role;
grant execute on function save_attendance to service_role;
```

## 4. Get the URL and key

- **Project URL**: shown in the project's **Connect** window (looks like `https://xxxx.supabase.co`).
- **Key**: **Project Settings > API Keys**. Copy a **secret** key (`sb_secret_...`) or the
  legacy `service_role` key. Do NOT use the publishable/anon key: the app will be refused.
- This key has full access. Never put it in GitHub, chat or screenshots.

## 6-7. Put the files on GitHub

1. On github.com click **New repository**, name it `usams`, choose **Private**, create it.
2. Click **uploading an existing file**. Upload `app.py`, `requirements.txt`, `README.md`, `.gitignore`.
3. For the fifth file click **Add file > Create new file**, type the name
   `.streamlit/config.toml` (the `/` makes the folder), paste its content and commit.
   If your computer hides `.gitignore`, create it the same way.

## 8-11. Deploy

1. Go to share.streamlit.io and sign in with GitHub (allow access to your private repository).
2. Click **Create app**, choose your repository, branch `main`, main file `app.py`.
3. In **Advanced settings** choose Python **3.12**, then click **Deploy**.

## 5 and 10. Admin accounts and secrets

1. Open your new app. With no accounts yet, it shows a **password hash** tool.
2. Type a strong password, press Enter, copy the result.
3. In Streamlit Cloud open your app's **Settings > Secrets**, paste this with your values, and save:

```toml
SUPABASE_URL = "https://YOUR-PROJECT-ID.supabase.co"
SUPABASE_KEY = "YOUR-SUPABASE-SECRET-KEY"

[users.admin]
password_hash = "PASTE-THE-HASH-HERE"
role = "admin"

# Optional teacher account. For an email login use quotes: [users."name@uni.edu"]
[users.teacher1]
password_hash = "PASTE-ANOTHER-HASH-HERE"
role = "teacher"
```

To make a second hash before adding any account, repeat step 2 with another password.
Later, add new staff by temporarily removing all `[users...]` blocks, making the hash, and restoring them.
Remove a block to remove that person's access.

## 12. Test checklist (use made-up names only)

1. Log in; try a wrong password too.
2. Add department `Demo Department`, class semester 1 section A, subject `DEMO101`.
3. Assign the subject to the class.
4. Add students `DEMO-001 Test Student One` and `DEMO-002 Test Student Two`.
5. Mark attendance: Load, Mark all present, untick one, Save, confirm.
6. Load the same session again: saved marks appear. Change one and save.
7. Check Dashboard and Reports; download Excel, CSV and PDF.
8. Reboot the app from Streamlit Cloud; the data is still there.

## Good to know

- Deleting a student hides them; their history stays. Adding the same roll number restores them.
- PDF files show Latin characters only (Urdu names appear as `?`). Excel and CSV keep them.
- The 5-attempt login lock applies per browser session only, so use long, unique passwords.
- Free Supabase projects can pause when unused; restore them in the Supabase dashboard.
- Keep your own backups (download reports regularly).
- A Gemini feature could be added later; nothing here depends on it.# website-developer

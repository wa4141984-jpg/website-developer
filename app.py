"""University Student Attendance Management System (USAMS)."""
import hashlib
import hmac
import io
import re
import secrets
import time
from datetime import date, timedelta

import pandas as pd
import streamlit as st
from fpdf import FPDF
from supabase import create_client

st.set_page_config(page_title="USAMS", page_icon="🎓", layout="wide")

TIMEOUT = 30 * 60  # log out after 30 minutes without activity
NAME_RE = re.compile(r"^[^<>=+@\d][^<>]{1,99}$")
CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_-]{0,29}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------- Security ----------
def hash_password(password, salt=None):
    """Return 'salt$hash' using PBKDF2-SHA256."""
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600_000)
    return f"{salt}${digest.hex()}"


def verify_password(password, stored):
    salt = stored.split("$")[0]
    return hmac.compare_digest(hash_password(password, salt).encode(), stored.encode())


def read_secret(key):
    try:
        return st.secrets[key]
    except (KeyError, FileNotFoundError):
        return None


def valid_users():
    """Accounts from Secrets that are written in the correct format."""
    try:
        return {name.lower(): dict(account) for name, account in read_secret("users").items()
                if "$" in str(account.get("password_hash", ""))}
    except (AttributeError, TypeError):
        return {}


def setup_page():
    st.info("One setup step left. This is not an error: you need to create your admin account.")
    if read_secret("users") or read_secret("admin") or read_secret("password_hash"):
        st.error("Your Secrets contain account details in the wrong format. "
                 "Replace those lines with the block created below.")
    password = st.text_input("1. Type a new admin password (10 or more characters), then press Enter",
                             type="password")
    if not password:
        return
    if len(password) < 10:
        st.error("Use at least 10 characters.")
        return
    st.write("2. Copy this whole block (use the copy icon at its top right).")
    st.code(f'[users.admin]\npassword_hash = "{hash_password(password)}"\nrole = "admin"',
            language="toml")
    st.write("3. In Streamlit Cloud, open **Manage app > ⋮ > Settings > Secrets**. Paste the block "
             "**at the bottom**, below your SUPABASE lines, and click **Save changes**.")
    st.write("4. Wait one minute, reload this page, and log in with username **admin** "
             "and the password you typed.")


def login_page():
    st.title("🎓 University Student Attendance Management System")
    users = valid_users()
    _, middle, _ = st.columns([1, 2, 1])
    with middle:
        if not users:
            setup_page()
            return
        with st.form("login"):
            username = st.text_input("Username or email").strip().lower()
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Log in", type="primary", width="stretch")
        if submitted:
            if time.time() < st.session_state.get("locked_until", 0):
                st.error("Too many failed attempts. Wait 5 minutes and try again.")
                return
            account = next((v for k, v in users.items() if k.lower() == username), None)
            if account and verify_password(password, account["password_hash"]):
                st.session_state.clear()
                st.session_state.update(user=username, role=account.get("role", "teacher"),
                                        seen=time.time())
                st.rerun()
            fails = st.session_state.get("fails", 0) + 1
            st.session_state.fails = fails
            if fails >= 5:
                st.session_state.update(locked_until=time.time() + 300, fails=0)
            time.sleep(1)
            st.error("Wrong username or password.")


# ---------- Database ----------
@st.cache_resource
def get_db():
    return create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])


def fetch(table, columns="*", order="id", **filters):
    """Read all matching rows. Supabase returns at most 1000 per request, so page through."""
    rows, start = [], 0
    while True:
        query = get_db().table(table).select(columns)
        for key, value in filters.items():
            column, _, op = key.partition("__")
            query = getattr(query, op or "eq")(column, value)
        for column in order.split(","):
            query = query.order(column)
        batch = query.range(start, start + 999).execute().data
        rows += batch
        if len(batch) < 1000:
            return rows
        start += 1000


def done(message):
    """Show a message after the page reloads."""
    st.session_state.flash = message
    st.rerun()


# ---------- Shared helpers ----------
def class_label(c, departments):
    return f"{departments[c['department_id']]} | Semester {c['semester']} | Section {c['section']}"


def lookups():
    departments = {d["id"]: d["name"] for d in fetch("departments", order="name,id")}
    classes = {c["id"]: class_label(c, departments)
               for c in fetch("classes", order="department_id,semester,section,id")}
    subjects = {s["id"]: f"{s['code']} - {s['name']}" for s in fetch("subjects", order="code,id")}
    return departments, classes, subjects


def pick(label, options, **kwargs):
    """Select box over an {id: label} dictionary."""
    return st.selectbox(label, list(options), format_func=options.get, **kwargs)


def percentage(present, total):
    return round(100 * present / total, 1) if total else 0.0


def summarise(df, columns):
    out = (df.assign(Present=df["status"].eq("Present"))
             .groupby(columns, as_index=False)
             .agg(Present=("Present", "sum"), Total=("Present", "size")))
    out["Absent"] = out["Total"] - out["Present"]
    out["Attendance %"] = (100 * out["Present"] / out["Total"]).round(1)
    return out


LABELS = {"session_date": "Date", "session_no": "Session", "department": "Department",
          "semester": "Semester", "section": "Section", "subject": "Subject",
          "roll_no": "Roll Number", "full_name": "Name", "status": "Status",
          "marked_by": "Marked By"}


# ---------- Pages ----------
def dashboard():
    st.header("Dashboard")
    departments, classes, subjects = lookups()
    students = fetch("students", "id", is_active=True)
    for col, (label, value) in zip(st.columns(3), [("Students", len(students)),
            ("Departments", len(departments)), ("Classes", len(classes))]):
        col.metric(label, value, border=True)

    recent = (get_db().table("attendance_sessions").select("*")
              .order("session_date", desc=True).order("id", desc=True).limit(50).execute().data)
    if not recent:
        st.info("No attendance yet. Add your departments, classes and students, then mark attendance.")
        return
    options = {s["id"]: f"{s['session_date']} #{s['session_no']} | {subjects[s['subject_id']]} | "
                        f"{classes[s['class_id']]}" for s in recent}
    chosen = pick("Session", options)
    df = pd.DataFrame(fetch("attendance_view", order="record_id",
                            session_id__in_=list(options)))
    if df.empty:
        st.info("These sessions have no records.")
        return
    one = df[df["session_id"] == chosen]
    present = int(one["status"].eq("Present").sum())
    for col, (label, value) in zip(st.columns(3), [("Present", present),
            ("Absent", len(one) - present), ("Attendance", f"{percentage(present, len(one))}%")]):
        col.metric(label, value, border=True)

    left, right = st.columns(2)
    with left:
        st.subheader("Present and absent by date")
        st.bar_chart(summarise(df, ["session_date"]), x="session_date",
                     y=["Present", "Absent"], color=["#1F4E79", "#C0504D"])
    with right:
        st.subheader("Attendance % by subject")
        st.bar_chart(summarise(df, ["subject"]), x="subject", y="Attendance %", color="#1F4E79")
    st.caption("Charts cover the latest 50 sessions.")
    st.subheader("Recent attendance records")
    latest = df.sort_values(["session_date", "record_id"], ascending=False).head(15)
    st.dataframe(latest[list(LABELS)].rename(columns=LABELS), hide_index=True, width="stretch")


def students_page():
    st.header("Students")
    _, classes, _ = lookups()
    rows = fetch("students", order="roll_no,id", is_active=True)
    view_tab, add_tab, edit_tab = st.tabs(["View and search", "Add", "Edit or delete"])

    with view_tab:
        term = st.text_input("Search by name or roll number").strip().lower()
        table = [{"Student ID": s["id"], "Roll Number": s["roll_no"], "Name": s["full_name"],
                  "Class": classes[s["class_id"]], "Email": s["email"] or ""}
                 for s in rows if term in s["full_name"].lower() or term in s["roll_no"].lower()]
        st.dataframe(table, hide_index=True, width="stretch")
        st.caption(f"{len(table)} student(s)")

    if not classes:
        add_tab.info("Create a class first (Departments and classes page).")
        return

    def student_form(key, current):
        with st.form(key):
            roll = st.text_input("Roll number", current.get("roll_no", ""), max_chars=30)
            name = st.text_input("Full name", current.get("full_name", ""), max_chars=100)
            ids = list(classes)
            index = ids.index(current["class_id"]) if current else 0
            class_id = pick("Department, semester and section", classes, index=index)
            email = st.text_input("Email (optional)", current.get("email") or "", max_chars=120)
            if st.form_submit_button("Save student", type="primary"):
                roll, name, email = roll.strip().upper(), name.strip(), email.strip()
                if not CODE_RE.match(roll):
                    st.error("Roll number: use letters, numbers, - / _ only.")
                elif not NAME_RE.match(name):
                    st.error("Enter a valid name (at least 2 characters).")
                elif email and not EMAIL_RE.match(email):
                    st.error("Enter a valid email address.")
                else:
                    return {"roll_no": roll, "full_name": name, "class_id": class_id,
                            "email": email or None, "is_active": True}

    with add_tab:
        data = student_form("add_student", {})
        if data:
            old = fetch("students", roll_no=data["roll_no"])
            if old and not old[0]["is_active"]:  # restore a deleted student
                get_db().table("students").update(data).eq("id", old[0]["id"]).execute()
            else:
                get_db().table("students").insert(data).execute()
            done("Student saved.")

    with edit_tab:
        if not rows:
            st.info("No students yet.")
            return
        by_id = {s["id"]: s for s in rows}
        sid = pick("Student", {i: f"{s['roll_no']} - {s['full_name']}" for i, s in by_id.items()})
        data = student_form(f"edit_{sid}", by_id[sid])
        if data:
            get_db().table("students").update(data).eq("id", sid).execute()
            done("Student updated.")
        sure = st.checkbox("I want to delete this student (past attendance is kept)", key=f"sure_{sid}")
        if st.button("Delete student", disabled=not sure):
            get_db().table("students").update({"is_active": False}).eq("id", sid).execute()
            done("Student deleted.")


def academics_page():
    st.header("Departments and classes")
    departments, classes, subjects = lookups()
    db = get_db()
    tabs = st.tabs(["Departments", "Classes (semester and section)", "Subjects", "Assign subjects"])

    def delete_box(table, options):
        if options:
            with st.expander("Delete"):
                item = pick("Item", options, key=f"del_{table}")
                if st.button("Delete selected", key=f"btn_{table}"):
                    db.table(table).delete().eq("id", item).execute()
                    done("Deleted.")

    with tabs[0]:
        with st.form("department", clear_on_submit=True):
            name = st.text_input("Department name", max_chars=100).strip()
            if st.form_submit_button("Add department"):
                if NAME_RE.match(name):
                    db.table("departments").insert({"name": name}).execute()
                    done("Department added.")
                st.error("Enter a valid name.")
        st.dataframe([{"Department": d} for d in departments.values()], hide_index=True, width="stretch")
        delete_box("departments", departments)

    with tabs[1]:
        if departments:
            with st.form("class"):
                dept = pick("Department", departments)
                semester = st.number_input("Semester", 1, 12, 1)
                section = st.text_input("Section (for example A)", max_chars=10).strip().upper()
                if st.form_submit_button("Add class"):
                    if CODE_RE.match(section):
                        db.table("classes").insert({"department_id": dept, "semester": int(semester),
                                                    "section": section}).execute()
                        done("Class added.")
                    st.error("Enter a section using letters or numbers.")
        else:
            st.info("Add a department first.")
        st.dataframe([{"Class": c} for c in classes.values()], hide_index=True, width="stretch")
        delete_box("classes", classes)

    with tabs[2]:
        with st.form("subject", clear_on_submit=True):
            code = st.text_input("Subject code", max_chars=30).strip().upper()
            title = st.text_input("Subject name", max_chars=100).strip()
            if st.form_submit_button("Add subject"):
                if CODE_RE.match(code) and NAME_RE.match(title):
                    db.table("subjects").insert({"code": code, "name": title}).execute()
                    done("Subject added.")
                st.error("Enter a valid code (no spaces) and name.")
        st.dataframe([{"Subject": s} for s in subjects.values()], hide_index=True, width="stretch")
        delete_box("subjects", subjects)

    with tabs[3]:
        if not (classes and subjects):
            st.info("Add at least one class and one subject first.")
            return
        class_id = pick("Class", classes, key="assign_class")
        current = [r["subject_id"] for r in fetch("class_subjects", order="subject_id", class_id=class_id)]
        chosen = st.multiselect("Subjects taught to this class", list(subjects), default=current,
                                format_func=subjects.get, key=f"assign_{class_id}")
        if st.button("Save assignment", type="primary"):
            added = [{"class_id": class_id, "subject_id": s} for s in chosen if s not in current]
            if added:
                db.table("class_subjects").insert(added).execute()
            for s in set(current) - set(chosen):
                db.table("class_subjects").delete().eq("class_id", class_id).eq("subject_id", s).execute()
            done("Subjects saved. (Subjects with attendance history cannot be removed.)")


@st.dialog("Confirm attendance")
def confirm_save(payload, present):
    total = len(payload["p_records"])
    st.write(f"Date: **{payload['p_date']}**, session **{payload['p_session_no']}**")
    st.write(f"Present: **{present}**, Absent: **{total - present}**")
    if st.button("Yes, save attendance", type="primary"):
        get_db().rpc("save_attendance", payload).execute()
        st.session_state.pop("roster_key", None)
        done("Attendance saved.")


def attendance_page():
    st.header("Mark attendance")
    departments = {d["id"]: d["name"] for d in fetch("departments", order="name,id")}
    if not departments:
        st.info("No departments yet.")
        return
    a, b, c = st.columns(3)
    with a:
        dept = pick("Department", departments)
    classes = fetch("classes", order="semester,section,id", department_id=dept)
    if not classes:
        st.info("This department has no classes yet.")
        return
    with b:
        semester = st.selectbox("Semester", sorted({x["semester"] for x in classes}))
    with c:
        class_id = pick("Section", {x["id"]: x["section"] for x in classes if x["semester"] == semester})
    _, _, subjects = lookups()
    assigned = {r["subject_id"]: subjects[r["subject_id"]]
                for r in fetch("class_subjects", order="subject_id", class_id=class_id)}
    if not assigned:
        st.info("Assign subjects to this class first.")
        return
    a, b, c = st.columns(3)
    with a:
        subject = pick("Subject", assigned)
    with b:
        day = st.date_input("Date", date.today(), max_value=date.today() + timedelta(days=1))
    with c:
        number = int(st.number_input("Session number (use 2 for a second class that day)", 1, 10, 1))

    key = f"{class_id}_{subject}_{day}_{number}"
    if st.button("Load students", type="primary"):
        st.session_state.roster_key = key
        st.session_state.default = None
    if st.session_state.get("roster_key") != key:
        return

    session = fetch("attendance_sessions", class_id=class_id, subject_id=subject,
                    session_date=str(day), session_no=number)
    saved = {}
    if session:
        saved = {r["student_id"]: r["status"] for r in
                 fetch("attendance_records", session_id=session[0]["id"])}
        owner = session[0]["marked_by"]
        if st.session_state.role != "admin" and owner != st.session_state.user:
            st.error(f"Already marked by {owner}. Only that person or an admin can correct it.")
            return
        st.warning(f"Already saved by {owner}. Saving again corrects this session.")

    if session:  # corrections use the students recorded at the time
        students = fetch("students", order="roll_no,id", id__in_=list(saved))
    else:
        students = fetch("students", order="roll_no,id", class_id=class_id, is_active=True)
    if not students:
        st.info("No students in this class.")
        return

    a, b = st.columns(2)
    for col, label, value in [(a, "Mark all present", True), (b, "Mark all absent", False)]:
        if col.button(label, width="stretch"):
            st.session_state.default = value
            st.session_state.version = st.session_state.get("version", 0) + 1
    default = st.session_state.default
    frame = pd.DataFrame([{
        "id": s["id"], "Roll Number": s["roll_no"], "Name": s["full_name"],
        "Present": saved.get(s["id"]) == "Present" if default is None else default,
    } for s in students])
    edited = st.data_editor(
        frame, hide_index=True, width="stretch", disabled=["Roll Number", "Name"],
        column_config={"id": None, "Present": st.column_config.CheckboxColumn(
            "Present", help="Unticked means Absent")},
        key=f"editor_{key}_{st.session_state.get('version', 0)}")
    present = int(edited["Present"].sum())
    st.caption(f"Ticked = Present, unticked = Absent. Present {present} of {len(edited)}.")
    if st.button("Save attendance", type="primary"):
        records = [{"student_id": int(r.id), "status": "Present" if r.Present else "Absent"}
                   for r in edited.itertuples()]
        confirm_save({"p_class_id": class_id, "p_subject_id": subject, "p_date": str(day),
                      "p_session_no": number, "p_user": st.session_state.user,
                      "p_records": records}, present)


def safe_cells(df):
    """Stop spreadsheet programs from running text as a formula."""
    return df.map(lambda v: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v)


def to_excel(records, summary):
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, df in [("Records", records), ("Summary", summary)]:
            safe_cells(df).to_excel(writer, sheet_name=name, index=False)
            for column in writer.sheets[name].columns:
                writer.sheets[name].column_dimensions[column[0].column_letter].width = 22
    return buffer.getvalue()


def to_pdf(records, title):
    def clean(value):  # built-in PDF fonts support Latin characters only
        return str(value).encode("latin-1", "replace").decode("latin-1")

    pdf = FPDF(orientation="L")
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, clean(title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=8)
    columns = ["Date", "Session", "Subject", "Roll Number", "Name", "Status"]
    with pdf.table(col_widths=(22, 15, 60, 30, 55, 18)) as table:
        table.row(columns)
        for row in records[columns].itertuples(index=False):
            table.row([clean(v) for v in row])
    return bytes(pdf.output())


def reports_page():
    st.header("Attendance reports")
    departments, _, subjects = lookups()
    students = {s["id"]: f"{s['roll_no']} - {s['full_name']}"
                for s in fetch("students", order="roll_no,id")}
    a, b = st.columns(2)
    period = a.selectbox("Period", ["Daily", "Weekly", "Monthly", "Custom"])
    day = b.date_input("Date inside the period", date.today())
    if period == "Daily":
        start = end = day
    elif period == "Weekly":
        start = day - timedelta(days=day.weekday())
        end = start + timedelta(days=6)
    elif period == "Monthly":
        start = day.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    else:
        start = a.date_input("From", day - timedelta(days=90))
        end = b.date_input("To", day)
    filters = {"session_date__gte": str(start), "session_date__lte": str(end)}
    for col, label, column, options in zip(
            st.columns(3), ["Department", "Subject", "Student"],
            ["department_id", "subject_id", "student_id"], [departments, subjects, students]):
        value = col.selectbox(label, [None, *options],
                              format_func=lambda x, o=options: o.get(x, "All"))
        if value is not None:
            filters[column] = value

    df = pd.DataFrame(fetch("attendance_view", order="session_date,roll_no,record_id", **filters))
    st.caption(f"Report from {start} to {end}")
    if df.empty:
        st.info("No attendance found for these filters.")
        return
    present = int(df["status"].eq("Present").sum())
    for col, (label, value) in zip(st.columns(3), [("Present", present),
            ("Absent", len(df) - present), ("Attendance", f"{percentage(present, len(df))}%")]):
        col.metric(label, value, border=True)

    records = df[list(LABELS)].rename(columns=LABELS)
    group = st.radio("Summary by", ["Student", "Subject", "Department"], horizontal=True)
    columns = {"Student": ["roll_no", "full_name"], "Subject": ["subject"],
               "Department": ["department"]}[group]
    summary = summarise(df, columns).rename(columns=LABELS)
    st.dataframe(summary, hide_index=True, width="stretch")
    st.subheader("Records")
    st.dataframe(records, hide_index=True, width="stretch")

    name = f"attendance_{start}_{end}"
    a, b, c = st.columns(3)
    a.download_button("Download Excel", lambda: to_excel(records, summary), f"{name}.xlsx",
                      width="stretch")
    b.download_button("Download CSV", safe_cells(records).to_csv(index=False).encode("utf-8-sig"),
                      f"{name}.csv", "text/csv", width="stretch")
    c.download_button("Download PDF", lambda: to_pdf(records, f"Attendance {start} to {end}"),
                      f"{name}.pdf", "application/pdf", width="stretch")


def main():
    if "user" in st.session_state and time.time() - st.session_state.seen > TIMEOUT:
        st.session_state.clear()
    if st.session_state.get("user") not in valid_users():
        login_page()
        return
    st.session_state.seen = time.time()

    pages = {"Dashboard": dashboard, "Mark attendance": attendance_page, "Reports": reports_page}
    if st.session_state.role == "admin":  # teachers cannot open management pages
        pages |= {"Students": students_page, "Departments and classes": academics_page}
    with st.sidebar:
        st.title("🎓 USAMS")
        st.caption(f"Signed in as {st.session_state.user} ({st.session_state.role})")
        choice = st.radio("Menu", list(pages))
        if st.button("Log out", width="stretch"):
            st.session_state.clear()
            st.rerun()

    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))
    if not (read_secret("SUPABASE_URL") and read_secret("SUPABASE_KEY")):
        st.error("Add SUPABASE_URL and SUPABASE_KEY to Streamlit Secrets.")
        return
    try:
        pages[choice]()
    except Exception as error:
        code = getattr(error, "code", None)
        if code == "23505":
            st.error("This record already exists.")
        elif code == "23503":
            st.error("Not allowed: other records (students or attendance) depend on this item.")
        else:
            print(f"Database/app error: {error!r}")  # visible in Streamlit Cloud logs only
            st.error("Could not complete the action. Check your internet connection, Supabase "
                     "project (it may be paused), secrets and SQL setup, then try again.")


main()

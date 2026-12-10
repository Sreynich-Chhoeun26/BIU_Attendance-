# BELTEI IU Attendance Management System

A Python/Flask web application for managing student records and recording university attendance. PostgREST provides the REST API and PostgreSQL stores the records.

## Features

- Dashboard counts for students, subjects, class sessions, and open sessions
- Manual attendance register with Present, Absent, Late, and Excused statuses
- Search students by ID/name while taking attendance
- Quick actions to set visible register statuses to Present or Absent
- Unique student/session attendance record, updated on resave rather than duplicated
- Student creation and search
- Student CSV import, editing, and deletion
- Subject and class-session management
- Attendance sheet image upload/camera capture, mark suggestions, review, and explicit confirmation
- Class-session creation and open/close control
- Attendance filters, summary counts, attendance rate, and CSV export
- Responsive web interface

## Stack

- Python 3 + Flask
- PostgREST REST API
- PostgreSQL
- HTML, CSS, JavaScript

## Setup

### 1. Create PostgreSQL database and tables

Create a database (for example `beltei_attendance`) and run:

```bash
psql -d beltei_attendance -f schema.sql
```

The SQL creates or upgrades tables and adds fictional demo records. Do not use demo identities as real student records. Re-run the schema after updating an existing database so it has the student profile fields and `scan` attendance method.

### 2. Configure PostgREST

Configure PostgREST to connect to your PostgreSQL database and expose the `public` schema. This application expects the following endpoints at the API root:

- `/students`
- `/subjects`
- `/class_sessions`
- `/attendance`

The default URL is `http://localhost:3000`. Change `POSTGREST_URL` in `.env` if your API uses another address.

Configure a restricted database role and authentication according to the official PostgREST documentation. Do not expose PostgreSQL credentials or privileged API keys in browser code. For a real deployment, require authenticated lecturer/admin accounts and use database permissions or row-level security appropriate to those roles.

### 3. Install and run Flask

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Windows:

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Edit `.env` and set a random `FLASK_SECRET_KEY` and the correct `POSTGREST_URL`. Then run:

```bash
python app.py
```

Open `http://127.0.0.1:5000`.

## How to use it

1. Import the class roster from CSV or add students in **Students**. CSV columns can include `student_id`, `full_name`, `full_name_khmer`, `gender`, `batch`, `payment_status`, `degree`, `status`, `major`, `year_level`, and `semester`. Keep rows in the same order as the printed sheet; an optional `sheet_order` column sets that order.
2. Add subjects and create open class sessions in **Classes & Subjects**.
3. Use **Scan Sheet** to photograph/upload a sheet, select the session represented by one attendance column, and adjust the column-center percentage if needed.
4. Review the proposed marks and roster mapping. Dark marks are suggested as Present, red marks are flagged for review, and blanks are left unmarked. Correct every row as needed.
5. Press **Confirm Attendance** to save selected statuses. Unmarked rows are skipped; scans do not save attendance before confirmation.
6. Use **Attendance Records** or **Reports** to filter records and export a CSV.

## Notes and limitations

- This is a learning prototype, not an official BELTEI IU system.
- The application currently does not include login/authentication screens. **Sign Out** only clears the current Flask browser session; it does not sign out an account or restrict access. Do not expose it publicly or use real student records until authentication, authorization, HTTPS, and appropriate database permissions are implemented.
- The CSV export is intended for authorized staff; protect the app and API before deployment.
- Attendance rate formula: `(Present + Late) / (Present + Absent + Late) * 100`; Excused records are excluded. The report describes only the records included by the selected filters.
- The scanner uses local OpenCV image processing and does not upload images to a third party. It detects a single selected column from the provided BELTEI sheet layout and maps rows by roster order; it does not OCR student IDs or Khmer text. Adjust the column center and verify all student IDs and proposed statuses in the review screen before confirming. The image shown so far is one filled sample, so recognition must be validated against each class's sheet/photo conditions.
- For a larger production system, use a transactional bulk-upsert endpoint/RPC to save the entire register atomically. The current starter submits each student's record separately.
- If a PostgREST error occurs, check the API URL, exposed schema, table grants, and authentication setup.

## Suggested future improvements

1. Add lecturer/admin login and role-based access control.
2. Add audit history for attendance changes.
3. Add pagination and date-range reporting.
4. Add timetable import and class roster enrollment.
5. Add automated tests for attendance save, duplicate prevention, and session closing.

# BIU_Attendance-

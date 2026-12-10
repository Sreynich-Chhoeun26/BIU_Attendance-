import csv
import io
import json
import os
import tempfile
import uuid

import cv2
import numpy as np
import requests
from dotenv import load_dotenv
from flask import Flask, Response, flash, redirect, render_template, request, send_file, session, url_for
from werkzeug.utils import secure_filename

load_dotenv()
app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or os.urandom(32)
app.config["MAX_CONTENT_LENGTH"] = 15 * 1024 * 1024

POSTGREST_URL = os.getenv("POSTGREST_URL", "http://localhost:3000").rstrip("/")
POSTGREST_API_KEY = os.getenv("POSTGREST_API_KEY", "")
API_HEADERS = {"Content-Type": "application/json", "Prefer": "return=representation"}
if POSTGREST_API_KEY:
    API_HEADERS["Authorization"] = f"Bearer {POSTGREST_API_KEY}"


class APIError(Exception):
    pass


def api_request(method, path, *, params=None, payload=None, headers=None):
    request_headers = {**API_HEADERS, **(headers or {})}
    try:
        response = requests.request(
            method,
            f"{POSTGREST_URL}/{path}",
            headers=request_headers,
            params=params,
            json=payload,
            timeout=12,
        )
        if not response.ok:
            detail = response.text[:400]
            raise APIError(f"PostgREST returned HTTP {response.status_code}: {detail}")
        if response.status_code == 204 or not response.content:
            return []
        return response.json()
    except requests.RequestException as exc:
        raise APIError("Cannot connect to PostgREST. Check POSTGREST_URL and that the API is running.") from exc


def api_get(path, params=None):
    return api_request("GET", path, params=params)


def api_post(path, payload):
    return api_request("POST", path, payload=payload)


def api_patch(path, params, payload):
    return api_request("PATCH", path, params=params, payload=payload)


def api_delete(path, params):
    return api_request("DELETE", path, params=params)


def fetch_dashboard_data():
    students = api_get("students", {"select": "student_id,full_name,major,year_level,semester", "order": "student_id.asc"})
    subjects = api_get("subjects", {"select": "subject_code,subject_name", "order": "subject_code.asc"})
    sessions = api_get("class_sessions", {
        "select": "id,subject_code,session_date,session_name,room,lecturer_name,status",
        "order": "session_date.desc,id.desc"
    })
    attendance = api_get("attendance", {
        "select": "id,student_id,session_id,status,marked_at",
        "order": "marked_at.desc,id.desc",
        "limit": "12"
    })
    return students, subjects, sessions, attendance


@app.errorhandler(APIError)
def handle_api_error(error):
    app.logger.warning("API operation failed: %s", error)
    flash(str(error), "error")
    return redirect(request.referrer or url_for("index"))


@app.post("/sign-out")
def sign_out():
    session.clear()
    flash("Local browser session cleared. This demo does not require a login.", "success")
    return redirect(url_for("index"))


@app.get("/")
def index():
    students, subjects, sessions, attendance = fetch_dashboard_data()
    open_sessions = [session for session in sessions if session["status"] == "open"]
    counts = {
        "students": len(students),
        "subjects": len(subjects),
        "sessions": len(sessions),
        "open_sessions": len(open_sessions),
    }
    return render_template(
        "index.html",
        counts=counts,
        students=students,
        subjects=subjects,
        sessions=sessions,
        attendance=attendance,
    )


@app.get("/attendance/take")
def take_attendance():
    session_id = request.args.get("session_id", "")
    sessions = api_get("class_sessions", {
        "select": "id,subject_code,session_date,session_name,room,status",
        "order": "session_date.desc,id.desc"
    })
    students = api_get("students", {
        "select": "student_id,full_name,major,year_level",
        "order": "student_id.asc"
    })
    chosen_session = None
    existing_by_student = {}
    if session_id:
        matches = api_get("class_sessions", {
            "id": f"eq.{session_id}",
            "select": "id,subject_code,session_date,session_name,room,status",
            "limit": "1"
        })
        chosen_session = matches[0] if matches else None
        if chosen_session:
            records = api_get("attendance", {
                "session_id": f"eq.{session_id}",
                "select": "student_id,status,marked_at"
            })
            existing_by_student = {row["student_id"]: row for row in records}
    return render_template(
        "take_attendance.html",
        sessions=sessions,
        students=students,
        chosen_session=chosen_session,
        existing_by_student=existing_by_student,
    )


@app.post("/attendance/save")
def save_attendance():
    session_id = request.form.get("session_id", "").strip()
    if not session_id.isdigit():
        flash("Please select a valid class session.", "error")
        return redirect(url_for("take_attendance"))

    sessions = api_get("class_sessions", {
        "id": f"eq.{session_id}",
        "select": "id,status",
        "limit": "1"
    })
    if not sessions:
        flash("Class session was not found.", "error")
        return redirect(url_for("take_attendance"))
    if sessions[0]["status"] != "open":
        flash("This session is closed. Reopen it before editing attendance.", "error")
        return redirect(url_for("take_attendance", session_id=session_id))

    students = api_get("students", {"select": "student_id"})
    valid_ids = {student["student_id"] for student in students}
    statuses = {"present", "absent", "late", "excused"}
    marked = 0

    for student_id in valid_ids:
        status = request.form.get(f"status_{student_id}", "").strip().lower()
        if status not in statuses:
            continue
        payload = {
            "student_id": student_id,
            "session_id": int(session_id),
            "status": status,
            "method": "manual",
        }
        # Upsert is protected by the unique(student_id, session_id) constraint.
        api_request(
            "POST",
            "attendance",
            payload=payload,
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        marked += 1

    flash(f"Saved attendance for {marked} student(s). Existing records were updated where applicable.", "success")
    return redirect(url_for("take_attendance", session_id=session_id))


@app.get("/sessions")
def sessions_page():
    sessions = api_get("class_sessions", {
        "select": "id,subject_code,session_date,session_name,room,lecturer_name,status",
        "order": "session_date.desc,id.desc"
    })
    subjects = api_get("subjects", {"select": "subject_code,subject_name", "order": "subject_code.asc"})
    return render_template("sessions.html", sessions=sessions, subjects=subjects)


@app.post("/sessions/create")
def create_session():
    subject_code = request.form.get("subject_code", "").strip()
    session_date = request.form.get("session_date", "").strip()
    session_name = request.form.get("session_name", "").strip()
    room = request.form.get("room", "").strip() or None
    lecturer_name = request.form.get("lecturer_name", "").strip() or None
    if not subject_code or not session_date or not session_name:
        flash("Subject, date, and session name are required.", "error")
        return redirect(url_for("sessions_page"))
    api_post("class_sessions", {
        "subject_code": subject_code,
        "session_date": session_date,
        "session_name": session_name,
        "room": room,
        "lecturer_name": lecturer_name,
        "status": "open",
    })
    flash("Class session created.", "success")
    return redirect(url_for("sessions_page"))


@app.post("/sessions/<int:session_id>/toggle")
def toggle_session(session_id):
    rows = api_get("class_sessions", {"id": f"eq.{session_id}", "select": "id,status", "limit": "1"})
    if not rows:
        flash("Class session not found.", "error")
        return redirect(url_for("sessions_page"))
    new_status = "closed" if rows[0]["status"] == "open" else "open"
    api_patch("class_sessions", {"id": f"eq.{session_id}"}, {"status": new_status})
    flash(f"Session {new_status}.", "success")
    return redirect(url_for("sessions_page"))


@app.get("/students")
def students_page():
    query = request.args.get("q", "").strip()
    params = {
        "select": "student_id,full_name,full_name_khmer,gender,batch,payment_status,degree,status,major,year_level,semester",
        "order": "student_id.asc",
    }
    if query:
        # Use PostgREST OR filters for exact ID or partial name search.
        safe_query = query.replace(",", "").replace("(", "").replace(")", "")
        params["or"] = (
            f"(student_id.ilike.*{safe_query}*,full_name.ilike.*{safe_query}*,"
            f"full_name_khmer.ilike.*{safe_query}*)"
        )
    students = api_get("students", params)
    return render_template("students.html", students=students, query=query)


@app.post("/students/create")
def create_student():
    student_id = request.form.get("student_id", "").strip()
    full_name = request.form.get("full_name", "").strip()
    major = request.form.get("major", "").strip() or None
    year_level = request.form.get("year_level", "").strip() or None
    semester = request.form.get("semester", "").strip() or None
    if not student_id or not full_name:
        flash("Student ID and full name are required.", "error")
        return redirect(url_for("students_page"))
    api_post("students", {
        "student_id": student_id,
        "full_name": full_name,
        "full_name_khmer": request.form.get("full_name_khmer", "").strip() or None,
        "gender": request.form.get("gender", "").strip() or None,
        "batch": request.form.get("batch", "").strip() or None,
        "payment_status": request.form.get("payment_status", "").strip() or None,
        "degree": request.form.get("degree", "").strip() or None,
        "status": request.form.get("status", "active").strip() or "active",
        "major": major,
        "year_level": year_level,
        "semester": semester,
    })
    flash("Student added.", "success")
    return redirect(url_for("students_page"))


@app.post("/students/import")
def import_students():
    upload = request.files.get("file")
    if not upload or not upload.filename:
        flash("Choose a CSV file to import.", "error")
        return redirect(url_for("students_page"))
    if not upload.filename.lower().endswith(".csv"):
        flash("Student import accepts CSV files only.", "error")
        return redirect(url_for("students_page"))
    try:
        text = upload.stream.read().decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(text)))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise APIError("Could not read the student CSV. Save it as UTF-8 CSV and try again.") from exc
    valid_rows = []
    for row_index, row in enumerate(rows, start=1):
        student_id = (row.get("student_id") or row.get("Student ID") or "").strip()
        full_name = (row.get("full_name") or row.get("Full Name") or row.get("Full Name (Latin)") or "").strip()
        if not student_id or not full_name:
            continue
        valid_rows.append({
            "student_id": student_id,
            "full_name": full_name,
            "full_name_khmer": (row.get("full_name_khmer") or row.get("Full Name (Khmer)") or "").strip() or None,
            "gender": (row.get("gender") or row.get("Gender") or "").strip() or None,
            "batch": (row.get("batch") or row.get("Batch") or "").strip() or None,
            "payment_status": (row.get("payment_status") or row.get("Payment Status") or "").strip() or None,
            "degree": (row.get("degree") or row.get("Degree") or "").strip() or None,
            "status": (row.get("status") or row.get("Status") or "active").strip().lower() or "active",
            "major": (row.get("major") or row.get("Major") or "").strip() or None,
            "year_level": (row.get("year_level") or row.get("Year") or "").strip() or None,
            "semester": (row.get("semester") or row.get("Semester") or "").strip() or None,
            "sheet_order": row.get("sheet_order") or row.get("Sheet Order") or row_index,
        })
    if not valid_rows:
        flash("No valid students found. Include student_id and full_name columns.", "error")
        return redirect(url_for("students_page"))
    api_request(
        "POST",
        "students",
        payload=valid_rows,
        headers={"Prefer": "resolution=merge-duplicates,return=representation"},
    )
    flash(f"Imported {len(valid_rows)} student record(s).", "success")
    return redirect(url_for("students_page"))


@app.post("/students/<path:student_id>/delete")
def delete_student(student_id):
    api_delete("students", {"student_id": f"eq.{student_id}"})
    flash(f"Student {student_id} deleted.", "success")
    return redirect(url_for("students_page"))


@app.post("/students/<path:student_id>/update")
def update_student(student_id):
    full_name = request.form.get("full_name", "").strip()
    if not full_name:
        flash("Full name is required.", "error")
        return redirect(url_for("students_page"))
    api_patch("students", {"student_id": f"eq.{student_id}"}, {
        "full_name": full_name,
        "full_name_khmer": request.form.get("full_name_khmer", "").strip() or None,
        "gender": request.form.get("gender", "").strip() or None,
        "batch": request.form.get("batch", "").strip() or None,
        "payment_status": request.form.get("payment_status", "").strip() or None,
        "degree": request.form.get("degree", "").strip() or None,
        "status": request.form.get("status", "active").strip().lower() or "active",
        "major": request.form.get("major", "").strip() or None,
        "year_level": request.form.get("year_level", "").strip() or None,
        "semester": request.form.get("semester", "").strip() or None,
    })
    flash(f"Student {student_id} updated.", "success")
    return redirect(url_for("students_page"))


@app.get("/classes")
def classes_page():
    sessions = api_get("class_sessions", {
        "select": "id,subject_code,session_date,session_name,room,lecturer_name,status",
        "order": "session_date.desc,id.desc"
    })
    subjects = api_get("subjects", {"select": "subject_code,subject_name,major", "order": "subject_code.asc"})
    return render_template("classes.html", sessions=sessions, subjects=subjects)


@app.get("/attendance/records")
def attendance_records():
    return redirect(url_for("reports_page"))


@app.post("/subjects/create")
def create_subject():
    subject_code = request.form.get("subject_code", "").strip().upper()
    subject_name = request.form.get("subject_name", "").strip()
    major = request.form.get("major", "").strip() or None
    if not subject_code or not subject_name:
        flash("Subject code and subject name are required.", "error")
        return redirect(url_for("classes_page"))
    api_post("subjects", {"subject_code": subject_code, "subject_name": subject_name, "major": major})
    flash("Subject created.", "success")
    return redirect(url_for("classes_page"))


def _order_document_points(points):
    ordered = np.zeros((4, 2), dtype="float32")
    sums = points.sum(axis=1)
    differences = np.diff(points, axis=1).reshape(-1)
    ordered[0] = points[np.argmin(sums)]
    ordered[2] = points[np.argmax(sums)]
    ordered[1] = points[np.argmin(differences)]
    ordered[3] = points[np.argmax(differences)]
    return ordered


def _normalize_sheet(image_bytes):
    image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("The uploaded file is not a readable image.")
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 40, 130)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    page = None
    image_area = image.shape[0] * image.shape[1]
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        if cv2.contourArea(contour) < image_area * 0.20:
            break
        perimeter = cv2.arcLength(contour, True)
        polygon = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
        if len(polygon) == 4 and cv2.isContourConvex(polygon):
            page = _order_document_points(polygon.reshape(4, 2).astype("float32"))
            break
    if page is None:
        return cv2.resize(image, (700, 1000)), "Page corners were not found; detection used the full image. Review every row."
    target = np.array([[0, 0], [699, 0], [699, 999], [0, 999]], dtype="float32")
    transform = cv2.getPerspectiveTransform(page, target)
    return cv2.warpPerspective(image, transform, (700, 1000)), ""


def _detect_attendance_marks(image_bytes, column_center, student_count):
    sheet, warning = _normalize_sheet(image_bytes)
    hsv = cv2.cvtColor(sheet, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(sheet, cv2.COLOR_BGR2GRAY)
    marks = []
    row_start = 232
    row_step = (804 - row_start) / 34
    x_center = int(700 * column_center / 100)
    half_width = 9
    for row_index in range(min(student_count, 35)):
        y_center = int(row_start + row_index * row_step)
        y_margin = max(3, int(row_step * 0.31))
        cell_gray = gray[y_center - y_margin:y_center + y_margin, x_center - half_width:x_center + half_width]
        cell_hsv = hsv[y_center - y_margin:y_center + y_margin, x_center - half_width:x_center + half_width]
        if cell_gray.size == 0:
            raise ValueError("The selected attendance column falls outside the sheet image.")
        red_pixels = (
            ((cell_hsv[:, :, 0] <= 12) | (cell_hsv[:, :, 0] >= 170))
            & (cell_hsv[:, :, 1] >= 35)
            & (cell_hsv[:, :, 2] >= 30)
        )
        red_ratio = float(np.count_nonzero(red_pixels)) / red_pixels.size
        dark_ratio = float(np.count_nonzero(cell_gray < 100)) / cell_gray.size
        if red_ratio >= 0.005:
            status, confidence = "review_required", min(0.99, 0.55 + red_ratio * 5)
        elif dark_ratio >= 0.045:
            status, confidence = "present", min(0.99, 0.55 + dark_ratio * 3)
        else:
            status, confidence = "unmarked", max(0.5, 1 - dark_ratio * 6)
        marks.append({"row_number": row_index + 1, "predicted_status": status, "confidence": round(confidence, 2)})
    return marks, warning


def _scan_stage_path(token):
    try:
        uuid.UUID(hex=token)
    except (ValueError, TypeError, AttributeError):
        return None
    return os.path.join(tempfile.gettempdir(), f"beltei-attendance-scan-{token}.json")


def _scan_image_path(token):
    try:
        uuid.UUID(hex=token)
    except (ValueError, TypeError, AttributeError):
        return None
    return os.path.join(tempfile.gettempdir(), f"beltei-attendance-scan-{token}.jpg")


def _clear_scan_stage(token):
    for path in (_scan_stage_path(token), _scan_image_path(token)):
        if path and os.path.isfile(path):
            os.remove(path)


@app.get("/scan")
def scan_sheet():
    sessions = api_get("class_sessions", {
        "select": "id,subject_code,session_date,session_name,status",
        "order": "session_date.desc,id.desc"
    })
    students = api_get("students", {"select": "student_id", "order": "student_id.asc"})
    return render_template("scan.html", sessions=sessions, student_count=min(len(students), 35))


@app.post("/scan/analyze")
def analyze_sheet():
    upload = request.files.get("sheet_image")
    session_id = request.form.get("session_id", "").strip()
    if not upload or not upload.filename:
        flash("Choose or capture an attendance sheet image.", "error")
        return redirect(url_for("scan_sheet"))
    if not session_id.isdigit():
        flash("Choose the class session represented by the selected sheet column.", "error")
        return redirect(url_for("scan_sheet"))
    if upload.mimetype not in {"image/jpeg", "image/png", "image/webp"}:
        flash("Upload a JPG, PNG, or WebP image.", "error")
        return redirect(url_for("scan_sheet"))
    sessions = api_get("class_sessions", {
        "id": f"eq.{session_id}",
        "select": "id,subject_code,session_date,session_name,status",
        "limit": "1"
    })
    if not sessions or sessions[0]["status"] != "open":
        flash("Choose an existing open class session.", "error")
        return redirect(url_for("scan_sheet"))
    students = api_get("students", {
        "select": "student_id,full_name,major,year_level,semester,full_name_khmer,gender,batch,payment_status,degree,status,sheet_order",
        "order": "sheet_order.asc,student_id.asc",
    })
    students = students[:35]
    if not students:
        flash("Import the class roster before scanning an attendance sheet.", "error")
        return redirect(url_for("scan_sheet"))
    try:
        column_center = float(request.form.get("column_center", "50.5"))
        if not 40 <= column_center <= 75:
            raise ValueError("Column position must be between 40% and 75% of the page width.")
        image_bytes = upload.read()
        marks, warning = _detect_attendance_marks(image_bytes, column_center, len(students))
        normalized, _ = _normalize_sheet(image_bytes)
    except (ValueError, cv2.error) as exc:
        flash(f"Could not analyze this sheet: {exc}", "error")
        return redirect(url_for("scan_sheet"))
    token = uuid.uuid4().hex
    previous_token = session.get("scan_stage")
    if previous_token:
        _clear_scan_stage(previous_token)
    x_center = int(700 * column_center / 100)
    row_step = (804 - 232) / 34
    y_margin = max(3, int(row_step * 0.31))
    for mark in marks:
        y_center = int(232 + (mark["row_number"] - 1) * row_step)
        color = {
            "present": (45, 145, 85),
            "review_required": (20, 145, 225),
            "unmarked": (115, 125, 140),
        }[mark["predicted_status"]]
        cv2.rectangle(
            normalized,
            (x_center - 10, y_center - y_margin),
            (x_center + 10, y_center + y_margin),
            color,
            2,
        )
    preview_success, preview_bytes = cv2.imencode(".jpg", normalized, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not preview_success:
        raise APIError("Could not prepare the scan preview image.")
    stage = {
        "session_id": int(session_id),
        "session": sessions[0],
        "filename": secure_filename(upload.filename) or "attendance-sheet",
        "column_center": column_center,
        "warning": warning,
        "records": [
            {**mark, "student_id": student["student_id"], "full_name": student["full_name"]}
            for mark, student in zip(marks, students)
        ],
    }
    stage_path = _scan_stage_path(token)
    with open(stage_path, "w", encoding="utf-8") as stage_file:
        json.dump(stage, stage_file)
    image_path = _scan_image_path(token)
    with open(image_path, "wb") as image_file:
        image_file.write(preview_bytes.tobytes())
    session["scan_stage"] = token
    return redirect(url_for("review_scan"))


@app.get("/scan/review")
def review_scan():
    token = session.get("scan_stage", "")
    stage_path = _scan_stage_path(token)
    if not stage_path or not os.path.isfile(stage_path):
        session.pop("scan_stage", None)
        flash("Scan review expired. Upload the sheet again.", "error")
        return redirect(url_for("scan_sheet"))
    with open(stage_path, encoding="utf-8") as stage_file:
        stage = json.load(stage_file)
    students = api_get("students", {"select": "student_id,full_name", "order": "student_id.asc"})
    return render_template("scan_review.html", stage=stage, students=students, statuses=("present", "absent", "late", "excused"))


@app.get("/scan/image/<token>")
def scan_preview(token):
    if token != session.get("scan_stage"):
        return Response("Scan image not found.", status=404, mimetype="text/plain")
    image_path = _scan_image_path(token)
    if not image_path or not os.path.isfile(image_path):
        return Response("Scan image not found.", status=404, mimetype="text/plain")
    return send_file(image_path, mimetype="image/jpeg", conditional=True)


@app.post("/scan/confirm")
def confirm_scan():
    token = request.form.get("scan_token", "")
    if not token or token != session.get("scan_stage"):
        flash("Scan review expired. Upload the sheet again.", "error")
        return redirect(url_for("scan_sheet"))
    stage_path = _scan_stage_path(token)
    if not stage_path or not os.path.isfile(stage_path):
        session.pop("scan_stage", None)
        flash("Scan review expired. Upload the sheet again.", "error")
        return redirect(url_for("scan_sheet"))
    with open(stage_path, encoding="utf-8") as stage_file:
        stage = json.load(stage_file)
    session_id = stage["session_id"]
    sessions = api_get("class_sessions", {
        "id": f"eq.{session_id}",
        "select": "id,status",
        "limit": "1"
    })
    if not sessions or sessions[0]["status"] != "open":
        flash("The class session is no longer open. Reopen it before confirming this scan.", "error")
        return redirect(url_for("review_scan"))
    students = api_get("students", {"select": "student_id"})
    valid_ids = {student["student_id"] for student in students}
    allowed_statuses = {"present", "absent", "late", "excused"}
    seen = set()
    payloads = []
    for index, record in enumerate(stage["records"]):
        student_id = request.form.get(f"student_id_{index}", "").strip()
        status = request.form.get(f"status_{index}", "").strip().lower()
        if not status:
            continue
        if status not in allowed_statuses or student_id not in valid_ids:
            flash("Fix invalid student or attendance selections before confirming.", "error")
            return redirect(url_for("review_scan"))
        if student_id in seen:
            flash("Each student can appear only once in a scan review.", "error")
            return redirect(url_for("review_scan"))
        seen.add(student_id)
        payloads.append({
            "student_id": student_id,
            "session_id": session_id,
            "status": status,
            "method": "scan",
        })
    if not payloads:
        flash("Select at least one attendance status to confirm.", "error")
        return redirect(url_for("review_scan"))
    for payload in payloads:
        api_request(
            "POST",
            "attendance",
            payload=payload,
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
    _clear_scan_stage(token)
    session.pop("scan_stage", None)
    flash(f"Confirmed {len(payloads)} scanned attendance record(s).", "success")
    return redirect(url_for("reports_page", session_id=session_id))


@app.get("/reports")
def reports_page():
    sessions = api_get("class_sessions", {
        "select": "id,subject_code,session_date,session_name",
        "order": "session_date.desc,id.desc"
    })
    session_id = request.args.get("session_id", "").strip()
    student_id = request.args.get("student_id", "").strip()
    params = {"select": "id,student_id,session_id,status,method,marked_at", "order": "session_id.desc,student_id.asc", "limit": "5000"}
    if session_id.isdigit():
        params["session_id"] = f"eq.{session_id}"
    if student_id:
        params["student_id"] = f"eq.{student_id}"
    records = api_get("attendance", params)
    students = api_get("students", {"select": "student_id,full_name,major", "order": "student_id.asc"})
    student_map = {s["student_id"]: s for s in students}
    session_map = {str(s["id"]): s for s in sessions}

    report_rows = []
    for record in records:
        student = student_map.get(record["student_id"], {})
        session = session_map.get(str(record["session_id"]), {})
        report_rows.append({
            **record,
            "full_name": student.get("full_name", "Unknown student"),
            "subject_code": session.get("subject_code", "Unknown subject"),
            "session_date": session.get("session_date", ""),
            "session_name": session.get("session_name", ""),
        })

    totals = {status: sum(1 for row in report_rows if row["status"] == status)
              for status in ("present", "absent", "late", "excused")}
    counted = totals["present"] + totals["absent"] + totals["late"]
    totals["attendance_rate"] = round((totals["present"] + totals["late"]) / counted * 100, 1) if counted else 0

    return render_template(
        "reports.html",
        sessions=sessions,
        students=students,
        rows=report_rows,
        totals=totals,
        selected_session=session_id,
        selected_student=student_id,
    )


@app.get("/reports/export.csv")
def export_csv():
    session_id = request.args.get("session_id", "").strip()
    student_id = request.args.get("student_id", "").strip()
    params = {"select": "student_id,session_id,status,method,marked_at", "order": "session_id.desc,student_id.asc", "limit": "5000"}
    if session_id.isdigit():
        params["session_id"] = f"eq.{session_id}"
    if student_id:
        params["student_id"] = f"eq.{student_id}"
    records = api_get("attendance", params)
    students = api_get("students", {"select": "student_id,full_name"})
    sessions = api_get("class_sessions", {"select": "id,subject_code,session_date,session_name"})
    student_map = {s["student_id"]: s["full_name"] for s in students}
    session_map = {str(s["id"]): s for s in sessions}
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Student ID", "Student Name", "Subject", "Date", "Session", "Status", "Method", "Marked At"])
    for row in records:
        session = session_map.get(str(row["session_id"]), {})
        writer.writerow([
            row["student_id"], student_map.get(row["student_id"], ""),
            session.get("subject_code", ""), session.get("session_date", ""),
            session.get("session_name", ""), row["status"], row["method"], row.get("marked_at", "")
        ])
    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=beltei_attendance_report.csv"},
    )


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")

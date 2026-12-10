import io
import unittest
from unittest.mock import patch

import cv2
import numpy as np

import app


class AttendanceMarkDetectionTests(unittest.TestCase):
    def make_sheet(self, mark=None):
        image = np.full((1000, 700, 3), (145, 170, 142), dtype=np.uint8)
        if mark == "check":
            cv2.line(image, (348, 232), (352, 236), (35, 45, 50), 2)
            cv2.line(image, (352, 236), (359, 227), (35, 45, 50), 2)
        elif mark == "red":
            cv2.line(image, (348, 232), (359, 228), (20, 20, 230), 2)
        success, encoded = cv2.imencode(".png", image)
        self.assertTrue(success)
        return encoded.tobytes()

    def test_suggests_present_for_dark_checkmark(self):
        marks, warning = app._detect_attendance_marks(self.make_sheet("check"), 50.5, 1)

        self.assertEqual(marks[0]["predicted_status"], "present")
        self.assertEqual(warning, "Page corners were not found; detection used the full image. Review every row.")

    def test_flags_red_ink_for_human_review(self):
        marks, _ = app._detect_attendance_marks(self.make_sheet("red"), 50.5, 1)

        self.assertEqual(marks[0]["predicted_status"], "review_required")

    def test_leaves_blank_cell_unmarked(self):
        marks, _ = app._detect_attendance_marks(self.make_sheet(), 50.5, 1)

        self.assertEqual(marks[0]["predicted_status"], "unmarked")

    def test_rejects_non_image_upload(self):
        with self.assertRaises(ValueError):
            app._detect_attendance_marks(b"not an image", 50.5, 1)


class ScanReviewFlowTests(unittest.TestCase):
    def setUp(self):
        app.app.config.update(TESTING=True, SECRET_KEY="test-secret")
        self.client = app.app.test_client()
        self.students = [
            {"student_id": "BIU-001", "full_name": "Demo Student One", "major": "Software Engineering"},
            {"student_id": "BIU-002", "full_name": "Demo Student Two", "major": "Software Engineering"},
        ]
        self.session_row = {
            "id": 4,
            "subject_code": "APP-II",
            "session_date": "2026-12-10",
            "session_name": "Week 11",
            "status": "open",
        }
        self.saved = []

    def api_get(self, path, params=None):
        params = params or {}
        if path == "class_sessions":
            return [self.session_row]
        if path == "students":
            return self.students
        if path == "attendance":
            return []
        if path == "subjects":
            return []
        return []

    def api_request(self, method, path, *, params=None, payload=None, headers=None):
        if method == "POST" and path == "attendance":
            self.saved.append(payload)
        return []

    def make_check_image(self):
        image = np.full((1000, 700, 3), (145, 170, 142), dtype=np.uint8)
        cv2.line(image, (348, 232), (352, 236), (35, 45, 50), 2)
        cv2.line(image, (352, 236), (359, 227), (35, 45, 50), 2)
        success, encoded = cv2.imencode(".png", image)
        self.assertTrue(success)
        return encoded.tobytes()

    def test_upload_requires_review_confirmation_and_skips_blank_rows(self):
        with patch.object(app, "api_get", side_effect=self.api_get), patch.object(
            app, "api_request", side_effect=self.api_request
        ):
            response = self.client.post(
                "/scan/analyze",
                data={
                    "session_id": "4",
                    "column_center": "50.5",
                    "sheet_image": (io.BytesIO(self.make_check_image()), "sheet.png"),
                },
                content_type="multipart/form-data",
                follow_redirects=True,
            )
            self.assertIn(b"Attendance Sheet Review", response.data)
            self.assertEqual(self.saved, [])

            with self.client.session_transaction() as browser_session:
                token = browser_session["scan_stage"]
            preview = self.client.get(f"/scan/image/{token}")
            self.assertEqual(preview.status_code, 200)
            self.assertEqual(preview.mimetype, "image/jpeg")
            preview.close()

            response = self.client.post(
                "/scan/confirm",
                data={
                    "scan_token": token,
                    "student_id_0": "BIU-001",
                    "status_0": "present",
                    "student_id_1": "BIU-002",
                    "status_1": "",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(self.saved[0]["student_id"], "BIU-001")
        self.assertEqual(self.saved[0]["status"], "present")
        self.assertEqual(self.saved[0]["method"], "scan")
        self.assertEqual(self.client.get(f"/scan/image/{token}").status_code, 404)

    def test_sign_out_clears_the_browser_session(self):
        with self.client.session_transaction() as browser_session:
            browser_session["scan_stage"] = "pending-scan"

        response = self.client.post("/sign-out")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")
        with self.client.session_transaction() as browser_session:
            self.assertNotIn("scan_stage", browser_session)


if __name__ == "__main__":
    unittest.main()

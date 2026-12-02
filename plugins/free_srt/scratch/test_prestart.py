"""Behavior tests for the request-side prestart lifecycle shared by job routes."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from werkzeug.exceptions import ClientDisconnected

from toolshub_free_srt.jobs import JobCancelled, JobRegistry
from toolshub_free_srt.routes.prestart import Prestart


def no_mapping(_error):
    return None


class PrestartTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.context = self.app.app_context()
        self.context.push()
        self.addCleanup(self.context.pop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = temp.name
        self.jobs = JobRegistry()
        self.task_id = self.jobs.reserve_transcription()
        self.prestart, refused = Prestart.claim(
            self.jobs, "transcription", self.task_id, id_key="task_id", default_code="preflight_failed",
        )
        self.assertIsNone(refused)
        self.upload = Path(self.dir, "upload.bin")
        self.upload.write_bytes(b"x")
        self.prestart.own(str(self.upload))
        self.user_file = Path(self.dir, "user-source.mp4")
        self.user_file.write_bytes(b"v")

    def status(self):
        return self.jobs.snapshot("transcription", self.task_id)["status"]

    def test_claim_refusal_returns_the_reservation_error_response(self):
        response, http_status = Prestart.claim(
            self.jobs, "transcription", "missing", id_key="task_id", default_code="x",
        )[1]
        self.assertEqual(http_status, 409)
        self.assertEqual(response.get_json()["error"]["code"], "reservation_not_found")

    def test_fail_removes_owned_files_and_records_failure(self):
        response, http_status = self.prestart.run(
            lambda: self.prestart.fail("bad input", "invalid_source"), no_mapping,
        )
        self.assertEqual(http_status, 400)
        self.assertEqual(response.get_json(), {
            "error": "bad input", "code": "invalid_source", "task_id": self.task_id,
        })
        self.assertEqual(self.status(), "failed")
        self.assertFalse(self.upload.exists())
        self.assertTrue(self.user_file.exists())

    def test_mapped_error_fails_with_its_code_and_unmapped_error_propagates(self):
        def raise_value():
            raise ValueError("boom")

        response, http_status = self.prestart.run(raise_value, lambda error: ("preflight_failed", 400))
        self.assertEqual((response.get_json()["code"], http_status), ("preflight_failed", 400))
        self.assertFalse(self.upload.exists())
        with self.assertRaises(ValueError):
            self.prestart.run(raise_value, no_mapping)

    def test_cancel_and_disconnect_end_cancelled_and_remove_owned_files(self):
        for error in (JobCancelled(), ClientDisconnected()):
            with self.subTest(error=type(error).__name__):
                self.upload.write_bytes(b"x")

                def body():
                    raise error

                response, http_status = self.prestart.run(body, no_mapping)
                self.assertEqual(http_status, 409)
                self.assertEqual(response.get_json(), {"task_id": self.task_id, "status": "cancelled"})
                self.assertEqual(self.status(), "cancelled")
                self.assertFalse(self.upload.exists())
                self.assertTrue(self.user_file.exists())

    def test_cancel_during_body_wins_over_failure(self):
        def body():
            self.jobs.cancel("transcription", self.task_id)
            return self.prestart.fail("late failure")

        _, http_status = self.prestart.run(body, no_mapping)
        self.assertEqual(http_status, 400)
        self.assertEqual(self.status(), "cancelled")

    def test_launch_queues_keeps_files_and_starts_worker(self):
        with patch("toolshub_free_srt.routes.prestart.threading.Thread") as thread:
            response = self.prestart.run(
                lambda: self.prestart.launch(print, ("a",), log="queued"), no_mapping,
            )
        self.assertEqual(response.get_json(), {"task_id": self.task_id, "status": "queued"})
        self.assertEqual(self.status(), "queued")
        self.assertTrue(self.upload.exists())
        thread.assert_called_once_with(target=print, args=("a",), kwargs={}, daemon=True)

    def test_launch_after_cancel_ends_cancelled_without_worker(self):
        self.jobs.cancel("transcription", self.task_id)
        with patch("toolshub_free_srt.routes.prestart.threading.Thread") as thread:
            _, http_status = self.prestart.run(
                lambda: self.prestart.launch(print, ()), no_mapping,
            )
        self.assertEqual(http_status, 409)
        thread.assert_not_called()
        self.assertFalse(self.upload.exists())


if __name__ == "__main__":
    unittest.main()

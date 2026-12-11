import io
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from PIL import Image

from hub.app import HubPaths, PROJECT_ROOT, create_app

LOCAL_HEADERS = {"Origin": "http://localhost", "X-Tools-Hub": "1"}


def png_bytes(color=(40, 100, 220, 180)):
    output = io.BytesIO()
    image = Image.new("RGBA", (32, 24), color)
    exif = Image.Exif()
    exif[270] = "private"
    image.save(output, format="PNG", exif=exif)
    return output.getvalue()


class PluginApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        paths = HubPaths(
            resource_root=PROJECT_ROOT,
            runtime_root=str(root),
            bundled_plugins=os.path.join(PROJECT_ROOT, "plugins"),
            external_plugins=str(root / "external_plugins"),
        )
        self.app = create_app({"TESTING": True, "HUB_PATHS": paths})
        self.client = self.app.test_client()

    def tearDown(self):
        runtime = self.app.extensions.get("plugin_runtimes", {}).get("image_universal_tools")
        if runtime:
            runtime.jobs.shutdown()
            runtime.uploads.close()
        self.temp.cleanup()

    def _upload(self, content, filename):
        response = self.client.post(
            "/image-tools/api/uploads",
            data={"files": (io.BytesIO(content), filename)},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        return response.get_json()["uploads"][0]["id"]

    def _wait_jobs(self, count):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            jobs = self.client.get("/image-tools/api/jobs").get_json()["jobs"]
            if len(jobs) >= count and all(job["status"] in {"completed", "failed", "cancelled"} for job in jobs[:count]):
                return jobs
            time.sleep(.05)
        self.fail("jobs did not finish")

    def test_plugin_and_freesrt_have_hub_navigation(self):
        image_page = self.client.get("/image-tools/")
        self.assertEqual(image_page.status_code, 200)
        self.assertIn("กลับ Tools Hub".encode("utf-8"), image_page.data)
        self.assertIn("default-src 'self'", image_page.headers["Content-Security-Policy"])
        self.assertNotIn("<script>window.", image_page.get_data(as_text=True))
        srt_page = self.client.get("/srt/")
        self.assertEqual(srt_page.status_code, 200)
        self.assertIn("hub-back-link", srt_page.get_data(as_text=True))

    def test_cross_origin_upload_is_rejected(self):
        response = self.client.post(
            "/image-tools/api/uploads",
            data={"files": (io.BytesIO(png_bytes()), "external.png")},
            content_type="multipart/form-data",
            headers={"Origin": "https://malicious.example", "Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("cross-origin", response.get_json()["error"].lower())

    def test_conversion_api_removes_metadata(self):
        upload_id = self._upload(png_bytes(), "ภาพตัวอย่าง.png")
        created = self.client.post(
            "/image-tools/api/jobs",
            json={
                "upload_ids": [upload_id],
                "operation": "convert",
                "settings": {"format": "WEBP", "quality": 82, "background": "transparent"},
            },
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        jobs = self._wait_jobs(1)
        self.assertEqual(jobs[0]["status"], "completed", jobs[0].get("error"))
        downloaded = self.client.get(jobs[0]["output_url"])
        self.assertEqual(downloaded.status_code, 200)
        with Image.open(io.BytesIO(downloaded.data)) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertFalse(image.getexif())
        downloaded.close()

    def test_svg_api_default_and_vector_downloads(self):
        capabilities = self.client.get("/image-tools/api/capabilities").get_json()
        self.assertIn("SVG", capabilities["formats"])
        for index, mode in enumerate((None, "vector"), start=1):
            with self.subTest(mode=mode):
                upload_id = self._upload(png_bytes(), f"source-{index}.png")
                settings = {"format": "SVG", "background": "transparent"}
                if mode:
                    settings["svg_mode"] = mode
                created = self.client.post("/image-tools/api/jobs", json={
                    "upload_ids": [upload_id], "operation": "convert", "settings": settings,
                })
                self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
                jobs = self._wait_jobs(index)
                job = next(job for job in jobs if job["filename"] == f"source-{index}.png")
                self.assertEqual(job["status"], "completed", job.get("error"))
                downloaded = self.client.get(job["output_url"])
                self.assertEqual(downloaded.status_code, 200)
                self.assertEqual(downloaded.mimetype, "image/svg+xml")
                self.assertIn(".svg", downloaded.headers["Content-Disposition"])
                root = ET.fromstring(downloaded.data)
                if mode == "vector":
                    self.assertTrue(root.findall("{http://www.w3.org/2000/svg}path"))
                else:
                    self.assertIsNotNone(root.find("{http://www.w3.org/2000/svg}image"))
                downloaded.close()

    def test_svg_api_rejects_unknown_mode_before_creating_job(self):
        for mode in ("unknown", None, [], {}):
            with self.subTest(mode=mode):
                upload_id = self._upload(png_bytes(), "source.png")
                response = self.client.post("/image-tools/api/jobs", json={
                    "upload_ids": [upload_id], "operation": "convert",
                    "settings": {"format": "SVG", "svg_mode": mode},
                })
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.client.get("/image-tools/api/jobs").get_json()["jobs"], [])

    def test_corrupt_file_does_not_stop_next_job(self):
        corrupt_id = self._upload(b"not-an-image", "broken.png")
        valid_id = self._upload(png_bytes(), "valid.png")
        response = self.client.post(
            "/image-tools/api/jobs",
            json={
                "upload_ids": [corrupt_id, valid_id],
                "operation": "convert",
                "settings": {"format": "PNG", "quality": 90, "background": "transparent"},
            },
        )
        self.assertEqual(response.status_code, 201)
        jobs = self._wait_jobs(2)
        statuses = {job["filename"]: job["status"] for job in jobs[:2]}
        self.assertEqual(statuses["broken.png"], "failed")
        self.assertEqual(statuses["valid.png"], "completed")

    def test_batch_registration_rolls_back_every_job_and_upload(self):
        first_id = self._upload(png_bytes(), "first.png")
        second_id = self._upload(png_bytes(), "second.png")
        runtime = self.app.extensions["plugin_runtimes"]["image_universal_tools"]
        original_reserve = runtime.jobs._reserve_output_locked
        calls = 0

        def fail_on_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("simulated reservation failure")
            return original_reserve(*args, **kwargs)

        runtime.jobs._reserve_output_locked = fail_on_second
        try:
            response = self.client.post(
                "/image-tools/api/jobs",
                json={
                    "upload_ids": [first_id, second_id],
                    "operation": "convert",
                    "settings": {"format": "PNG", "quality": 90, "background": "transparent"},
                },
            )
        finally:
            runtime.jobs._reserve_output_locked = original_reserve

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get("/image-tools/api/jobs").get_json()["jobs"], [])
        discarded = self.client.post(
            "/image-tools/api/uploads/discard",
            json={"upload_ids": [first_id, second_id]},
        )
        self.assertEqual(discarded.get_json()["discarded"], 2)
        self.assertFalse(runtime.jobs._reserved_outputs)

    def test_remove_background_requires_downloaded_model(self):
        upload_id = self._upload(png_bytes(), "subject.png")
        response = self.client.post(
            "/image-tools/api/jobs",
            json={
                "upload_ids": [upload_id],
                "operation": "remove_background",
                "settings": {"model_id": "fast-u2netp"},
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("ดาวน์โหลด", response.get_json()["error"])
        discarded = self.client.post("/image-tools/api/uploads/discard", json={"upload_ids": [upload_id]})
        self.assertEqual(discarded.get_json()["discarded"], 1)

    def test_same_size_corrupt_model_is_rejected_before_queueing(self):
        runtime = self.app.extensions["plugin_runtimes"]["image_universal_tools"]
        model = runtime.models.catalog.get("fast-u2netp")
        model_path = runtime.models.catalog.model_path(runtime.config.model_root, model)
        with open(model_path, "wb") as target:
            target.truncate(model["size_bytes"])
        upload_id = self._upload(png_bytes(), "subject.png")
        response = self.client.post(
            "/image-tools/api/jobs",
            json={
                "upload_ids": [upload_id],
                "operation": "remove_background",
                "settings": {"model_id": "fast-u2netp"},
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get("/image-tools/api/jobs").get_json()["jobs"], [])
        discarded = self.client.post("/image-tools/api/uploads/discard", json={"upload_ids": [upload_id]})
        self.assertEqual(discarded.get_json()["discarded"], 1)

    def test_hub_registration_wires_tasks_and_process_group(self):
        runtime = self.app.extensions["plugin_runtimes"]["image_universal_tools"]
        self.assertIs(runtime.hub_tasks, self.app.extensions["hub_tasks"])
        self.assertIs(runtime.process_group, self.app.extensions["hub_process_group"])
        self.assertIs(runtime.jobs.engine_service.process_group, self.app.extensions["hub_process_group"])

    def test_job_reports_to_hub_tasks_and_cancels_from_hub(self):
        runtime = self.app.extensions["plugin_runtimes"]["image_universal_tools"]
        started = threading.Event()
        release = threading.Event()

        def slow_process_request(request_path, cancel_event, on_process):
            on_process(None)
            started.set()
            while not cancel_event.is_set() and not release.is_set():
                cancel_event.wait(0.02)
            if cancel_event.is_set():
                raise InterruptedError("cancelled")
            return {"ok": True}

        with mock.patch.object(runtime.jobs.engine_service, "process_request", side_effect=slow_process_request):
            upload_id = self._upload(png_bytes(), "slow.png")
            created = self.client.post(
                "/image-tools/api/jobs",
                json={
                    "upload_ids": [upload_id],
                    "operation": "convert",
                    "settings": {"format": "PNG", "quality": 90, "background": "transparent"},
                },
            )
            self.assertEqual(created.status_code, 201)
            job_id = created.get_json()["jobs"][0]["id"]
            self.assertTrue(started.wait(timeout=3))

            hub_tasks = self.client.get("/api/hub/tasks").get_json()["tasks"]
            task = next((t for t in hub_tasks if t["plugin_id"] == "image_universal_tools"), None)
            self.assertIsNotNone(task)
            self.assertEqual(task["task_id"], f"job:{job_id}")
            self.assertTrue(task["cancellable"])

            self.assertFalse(runtime.prepare_restart())

            cancel_resp = self.client.post(
                f"/api/hub/tasks/image_universal_tools/{task['task_id']}/cancel",
                headers=LOCAL_HEADERS,
            )
            self.assertEqual(cancel_resp.status_code, 200)
            jobs = self._wait_jobs(1)
            self.assertEqual(jobs[0]["status"], "cancelled")
            self.assertEqual(self.client.get("/api/hub/tasks").get_json()["tasks"], [])

    def test_prepare_restart_rejects_new_work_until_cancelled(self):
        runtime = self.app.extensions["plugin_runtimes"]["image_universal_tools"]
        upload_id = self._upload(png_bytes(), "idle.png")
        self.assertTrue(runtime.prepare_restart())
        try:
            job_resp = self.client.post(
                "/image-tools/api/jobs",
                json={
                    "upload_ids": [upload_id],
                    "operation": "convert",
                    "settings": {"format": "PNG", "quality": 90, "background": "transparent"},
                },
            )
            self.assertEqual(job_resp.status_code, 409)
            dl_resp = self.client.post("/image-tools/api/models/fast-u2netp/download")
            self.assertEqual(dl_resp.status_code, 409)
        finally:
            runtime.cancel_restart()

        resumed = self.client.post(
            "/image-tools/api/jobs",
            json={
                "upload_ids": [upload_id],
                "operation": "convert",
                "settings": {"format": "PNG", "quality": 90, "background": "transparent"},
            },
        )
        self.assertEqual(resumed.status_code, 201)
        jobs = self._wait_jobs(1)
        self.assertEqual(jobs[0]["status"], "completed")

    def test_queued_job_blocks_prepare_restart_and_cancels_from_hub(self):
        runtime = self.app.extensions["plugin_runtimes"]["image_universal_tools"]
        started = threading.Event()
        release = threading.Event()

        def hold_first(request_path, cancel_event, on_process):
            on_process(None)
            started.set()
            while not cancel_event.is_set() and not release.is_set():
                cancel_event.wait(0.02)
            if cancel_event.is_set():
                raise InterruptedError("cancelled")
            return {"ok": True}

        with mock.patch.object(runtime.jobs.engine_service, "process_request", side_effect=hold_first):
            try:
                u1 = self._upload(png_bytes(), "one.png")
                u2 = self._upload(png_bytes(), "two.png")
                created = self.client.post(
                    "/image-tools/api/jobs",
                    json={
                        "upload_ids": [u1, u2],
                        "operation": "convert",
                        "settings": {"format": "PNG", "quality": 90, "background": "transparent"},
                    },
                )
                self.assertEqual(created.status_code, 201)
                second_id = created.get_json()["jobs"][1]["id"]
                self.assertTrue(started.wait(timeout=3))

                # Second job is still queued, blocks prepare_restart(), and cancels cleanly via Hub
                self.assertEqual(runtime.jobs.get(second_id).status, "queued")
                self.assertFalse(runtime.prepare_restart())
                cancel_second = self.client.post(
                    f"/api/hub/tasks/image_universal_tools/job:{second_id}/cancel",
                    headers=LOCAL_HEADERS,
                )
                self.assertEqual(cancel_second.status_code, 200)
                self.assertEqual(runtime.jobs.get(second_id).status, "cancelled")

                hub_tasks = self.client.get("/api/hub/tasks").get_json()["tasks"]
                self.assertEqual(len(hub_tasks), 1)
            finally:
                release.set()
                self.client.post("/image-tools/api/jobs/cancel-all")
                self._wait_jobs(2)


if __name__ == "__main__":
    unittest.main()

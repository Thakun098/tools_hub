import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app

from toolshub_free_srt import workers
from toolshub_free_srt.jobs import JobRegistry


class BoundedLogsTest(unittest.TestCase):
    def setUp(self):
        self.runtime = app.app.extensions["free_srt_runtime"]
        self.jobs = JobRegistry()
        self.enterContext(patch.object(self.runtime, "jobs", self.jobs))
        self.enterContext(patch.dict(app.app.config, TESTING=True))
        self.client = app.app.test_client()

    def _claim_job(self, kind):
        if kind == "transcription":
            identifier = self.jobs.reserve_transcription()
            job = self.jobs.claim(kind, identifier)
            return identifier, job, f"/api/transcribe/status/{identifier}"

        self.jobs.add_completed_transcription("video-source", {
            "status": "completed", "srt_filename": "video-source.srt", "has_video": True,
            "logs": [],
        })
        identifier, reason = self.jobs.reserve_render("video-source")
        self.assertIsNone(reason)
        job = self.jobs.claim(kind, identifier, parent_task_id="video-source")
        return identifier, job, f"/api/video-render/status/{identifier}"

    def test_full_status_keeps_last_500_of_10000_appended_lines_and_counts_initial_logs(self):
        _, job, url = self._claim_job("transcription")
        self.jobs.commit(job, status="queued", logs=["Job queued", "Media ready"])
        initial = self.client.get(url)
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.get_json()["logs"], ["Job queued", "Media ready"])
        with self.subTest(stage="before appending"):
            self.assertEqual(initial.get_json().get("log_total"), 2)

        lines = [f"segment {index:05d}" for index in range(10_000)]
        for line in lines[:-4]:
            self.jobs.log(job, line)
        self.jobs.begin_stage(job, "transcribing", log=lines[-4])
        self.jobs.log(job, lines[-3], public=True)
        self.jobs.commit(job, log=lines[-2])
        self.jobs.settle(job, cancelled={"status": "cancelled"},
                         failed={"status": "failed"}, fail_log=lines[-1])

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        with self.subTest(stage="response size"):
            self.assertLessEqual(len(response.data), 64 * 1024)
        with self.subTest(stage="retained lines"):
            self.assertEqual(len(data["logs"]), 500)
            self.assertEqual(data["logs"], lines[-500:])
            self.assertEqual(len(job["logs"]), 500)
        with self.subTest(stage="absolute total"):
            self.assertIs(type(data.get("log_total")), int)
            self.assertEqual(data["log_total"], 10_002)
        self.assertEqual(data["logs"][-1], "segment 09999")

    def test_both_status_endpoints_slice_by_absolute_since_and_reject_invalid_values(self):
        lines = [f"line {index}" for index in range(502)]
        for kind in ("transcription", "video_render"):
            _, job, url = self._claim_job(kind)
            for line in lines:
                self.jobs.log(job, line)
            for since, expected in (
                (None, lines[2:]), (0, lines[2:]), (1, lines[2:]), (2, lines[2:]),
                (3, lines[3:]), (500, ["line 500", "line 501"]), (501, ["line 501"]),
                (502, []), (503, []),
            ):
                with self.subTest(kind=kind, since=since):
                    query = {} if since is None else {"since": since}
                    response = self.client.get(url, query_string=query)
                    self.assertEqual(response.status_code, 200)
                    data = response.get_json()
                    self.assertEqual(len(data["logs"]), len(expected))
                    self.assertEqual(data["logs"], expected)
                    self.assertEqual(data.get("log_total"), 502)

            for since in ("", "-1", "1.5", "invalid", "1_0", "+1", " 1"):
                with self.subTest(kind=kind, invalid_since=since):
                    response = self.client.get(url, query_string={"since": since})
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.mimetype, "application/json")
                    error = response.get_json()["error"]
                    self.assertIs(type(error), str)
                    self.assertNotEqual(error.strip(), "")
            self.jobs.finish_prestart(job, "cancelled")

    def test_both_status_endpoints_redact_private_paths_in_full_and_incremental_json(self):
        path = Path("private-media/source.mp4").resolve()
        for kind in ("transcription", "video_render"):
            _, job, url = self._claim_job(kind)
            self.jobs.update(job, _private_paths=[str(path)])
            self.jobs.log(job, "Starting")
            self.jobs.log(job, f"Reading {path.as_posix()}")
            for query in ({}, {"since": 1}):
                with self.subTest(kind=kind, query=query):
                    response = self.client.get(url, query_string=query)
                    self.assertEqual(response.status_code, 200)
                    self.assertNotIn(path.as_posix(), response.get_data(as_text=True))
                    self.assertEqual(response.get_json()["logs"][-1], "Reading [private source]")
            self.jobs.finish_prestart(job, "cancelled")

    def test_both_status_endpoints_omit_internal_keys_in_full_and_incremental_json(self):
        for kind in ("transcription", "video_render"):
            identifier, job, url = self._claim_job(kind)
            self.jobs.update(job, _internal_marker="only for the worker")
            self.jobs.log(job, "Starting")
            for query in ({}, {"since": 0}):
                with self.subTest(kind=kind, query=query):
                    response = self.client.get(url, query_string=query)
                    self.assertEqual(response.status_code, 200)
                    data = response.get_json()
                    self.assertEqual(data["id"], identifier)
                    self.assertEqual([key for key in data if key.startswith("_")], [])
            self.jobs.finish_prestart(job, "cancelled")

    def test_whisper_runtime_error_matches_full_output_summary_with_and_without_error_lines(self):
        # transcription_worker catches this exception and records it as the job error.
        task_id, _, _ = self._claim_job("transcription")
        for count in (3, 12, 10_000):
            for with_errors in (False, True):
                with self.subTest(count=count, with_errors=with_errors):
                    output = [f"whisper output {index}" for index in range(count)]
                    if with_errors:
                        indexes = range(101, 10_000, 200) if count == 10_000 else (0, count // 2)
                        for index in indexes:
                            output[index] = f"ErRoR: failure at line {index}"

                    # Freeze the original full-list summary as the compatibility oracle.
                    error_lines = [line for line in output if line.lower().startswith("error:")]
                    if error_lines:
                        detail = "\n".join(error_lines)
                    else:
                        head = output[:5]
                        tail = output[-5:] if len(output) > 10 else []
                        detail = "\n".join(head + (["..."] if tail else []) + tail)
                    expected = f"whisper.cpp หยุดทำงานด้วยรหัส 2: {detail or 'ไม่มีข้อมูลเพิ่มเติม'}"

                    process = Mock(stdout=(f"  {line}\n" for line in output))
                    process.wait.return_value = 2
                    with (patch.object(self.runtime, "build_initial_prompt", return_value=""),
                          patch.object(workers.subprocess, "Popen", return_value=process)):
                        with self.assertRaises(RuntimeError) as raised:
                            workers.run_whisper_transcription(
                                self.runtime, "audio.wav", "model.bin", "out", "th", 2, task_id,
                            )
                    self.assertEqual(str(raised.exception), expected)


if __name__ == "__main__":
    unittest.main()

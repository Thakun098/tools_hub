"""Behavior tests for the per-app JobRegistry, driven through its public methods."""

import threading
import unittest
from unittest.mock import patch

from toolshub_free_srt.jobs import JobCancelled, JobRegistry, ReservationError


def complete_transcription(registry, task_id="done", has_video=True):
    registry.add_completed_transcription(task_id, {
        "status": "completed", "progress": 100, "logs": [], "error": None,
        "srt_filename": f"{task_id}.srt", "has_video": has_video,
        "_cancel_event": threading.Event(), "_process": None,
    })
    return task_id


class ReservationTest(unittest.TestCase):
    def setUp(self):
        self.jobs = JobRegistry()

    def test_only_one_job_holds_the_processing_slot(self):
        first = self.jobs.reserve_transcription()
        self.assertIsNotNone(first)
        self.assertIsNone(self.jobs.reserve_transcription())
        complete_transcription(self.jobs)
        self.assertEqual(self.jobs.reserve_render("done"), (None, "busy"))

    def test_closed_admission_refuses_new_jobs_until_reopened(self):
        complete_transcription(self.jobs)
        self.assertTrue(self.jobs.close_admission())
        self.assertIsNone(self.jobs.reserve_transcription())
        self.assertEqual(self.jobs.reserve_render("done"), (None, "busy"))
        self.jobs.reopen_admission()
        self.assertIsNotNone(self.jobs.reserve_transcription())
        self.assertFalse(self.jobs.close_admission())
        self.assertIsNone(self.jobs.reserve_transcription())

    def test_render_reservation_reports_why_it_was_refused(self):
        self.assertEqual(self.jobs.reserve_render("missing"), (None, "not_ready"))
        complete_transcription(self.jobs, "audio", has_video=False)
        self.assertEqual(self.jobs.reserve_render("audio"), (None, "no_video"))
        complete_transcription(self.jobs, "video")
        render_id, reason = self.jobs.reserve_render("video")
        self.assertIsNone(reason)
        self.assertEqual(self.jobs.snapshot("video_render", render_id)["status"], "reserved")

    def test_concurrent_reservations_admit_exactly_one(self):
        barrier = threading.Barrier(8)
        results = []

        def reserve():
            barrier.wait()
            results.append(self.jobs.reserve_transcription())

        threads = [threading.Thread(target=reserve) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(result is not None for result in results), 1)

    def test_expired_reservation_frees_the_slot_and_cannot_be_claimed(self):
        task_id = self.jobs.reserve_transcription()
        with patch("toolshub_free_srt.jobs.time.monotonic", return_value=10 ** 9):
            self.assertIsNotNone(self.jobs.reserve_transcription())
            with self.assertRaises(ReservationError) as raised:
                self.jobs.claim("transcription", task_id)
        self.assertEqual(raised.exception.code, "reservation_expired")
        self.assertEqual(self.jobs.snapshot("transcription", task_id)["status"], "cancelled")

    def test_a_reservation_is_claimed_once(self):
        task_id = self.jobs.reserve_transcription()
        job = self.jobs.claim("transcription", task_id)
        self.assertEqual(job["status"], "uploading")
        with self.assertRaises(ReservationError) as raised:
            self.jobs.claim("transcription", task_id)
        self.assertEqual(raised.exception.code, "reservation_claimed")

    def test_claimed_job_does_not_block_itself(self):
        task_id = self.jobs.reserve_transcription()
        self.jobs.claim("transcription", task_id)
        self.assertFalse(self.jobs.is_busy(exclude_transcription=task_id))
        self.assertTrue(self.jobs.is_busy())


class CancellationTest(unittest.TestCase):
    def setUp(self):
        self.jobs = JobRegistry()
        self.task_id = self.jobs.reserve_transcription()

    def test_cancelling_a_reservation_is_terminal_and_blocks_claim(self):
        self.assertEqual(self.jobs.cancel("transcription", self.task_id), ("cancelled", None))
        with self.assertRaises(ReservationError) as raised:
            self.jobs.claim("transcription", self.task_id)
        self.assertEqual(raised.exception.code, "reservation_cancelled")
        self.assertIsNotNone(self.jobs.reserve_transcription())

    def test_unknown_job_cancel_reports_none(self):
        self.assertEqual(self.jobs.cancel("video_render", "missing"), (None, None))

    def test_cancel_before_finalize_prevents_the_output(self):
        job = self.jobs.claim("transcription", self.task_id)
        self.assertEqual(self.jobs.cancel("transcription", self.task_id)[0], "cancelling")
        published = []
        with self.assertRaises(JobCancelled):
            self.jobs.commit(job, lambda: published.append("srt"), status="completed")
        self.assertEqual(published, [])
        self.jobs.settle(job, cancelled={"status": "cancelled", "error": None})
        self.assertEqual(self.jobs.snapshot("transcription", self.task_id)["status"], "cancelled")

    def test_cancel_racing_finalize_never_sees_a_half_published_job(self):
        job = self.jobs.claim("transcription", self.task_id)
        inside = threading.Event()
        release = threading.Event()
        cancel_result = []

        def publish():
            inside.set()
            release.wait(5)

        worker = threading.Thread(target=lambda: self.jobs.commit(job, publish, status="completed"))
        worker.start()
        self.assertTrue(inside.wait(5))
        canceller = threading.Thread(
            target=lambda: cancel_result.append(self.jobs.cancel("transcription", self.task_id)),
        )
        canceller.start()
        canceller.join(0.2)
        self.assertTrue(canceller.is_alive(), "cancel must wait for finalization to finish")
        release.set()
        worker.join(5)
        canceller.join(5)
        self.assertEqual(cancel_result, [("completed", None)])
        self.assertEqual(self.jobs.snapshot("transcription", self.task_id)["status"], "completed")

    def test_late_cancel_turns_a_worker_failure_into_cancellation(self):
        job = self.jobs.claim("transcription", self.task_id)
        self.jobs.cancel("transcription", self.task_id)
        self.jobs.settle(
            job, cancelled={"status": "cancelled", "error": None}, cancel_log="stopped",
            failed={"status": "failed", "error": "boom"}, fail_log="ERROR: boom",
        )
        state = self.jobs.snapshot("transcription", self.task_id)
        self.assertEqual((state["status"], state["error"]), ("cancelled", None))
        self.assertEqual(state["logs"], ["stopped"])

    def test_failure_without_cancel_is_reported(self):
        job = self.jobs.claim("transcription", self.task_id)
        self.jobs.settle(
            job, cancelled={"status": "cancelled", "error": None},
            failed={"status": "failed", "error": "boom"}, fail_log="ERROR: boom",
        )
        state = self.jobs.snapshot("transcription", self.task_id)
        self.assertEqual((state["status"], state["error"]), ("failed", "boom"))

    def test_late_cancel_during_prestart_wins_over_failure(self):
        job = self.jobs.claim("transcription", self.task_id)
        self.jobs.cancel("transcription", self.task_id)
        self.assertEqual(self.jobs.finish_prestart(job, "failed", "bad input"), "cancelled")


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.jobs = JobRegistry()

    def test_second_start_reports_the_running_download(self):
        self.assertIsNone(self.jobs.start_download("download", "model.bin"))
        self.assertEqual(self.jobs.start_download("download", "model.bin"), "downloading")

    def test_cancel_hands_back_the_response_to_close(self):
        self.jobs.start_download("download", "model.bin")
        job = self.jobs.job("download", "model.bin")
        response = object()
        self.jobs.update(job, _response=response, total_bytes=200)
        self.jobs.download_progress(job, 50)
        self.assertEqual(self.jobs.snapshots("download")["model.bin"]["progress"], 25)
        self.assertEqual(self.jobs.cancel_download("download", "model.bin"), ("cancelling", response))
        with self.assertRaises(JobCancelled):
            self.jobs.commit(job, status="completed")
        self.assertNotIn("_response", self.jobs.snapshots("download")["model.bin"])

    def test_cancel_of_finished_or_unknown_download(self):
        self.assertEqual(self.jobs.cancel_download("gpu_download", "cuda"), (None, None))
        self.jobs.start_download("gpu_download", "cuda")
        self.jobs.commit(self.jobs.job("gpu_download", "cuda"), status="completed")
        self.assertEqual(self.jobs.cancel_download("gpu_download", "cuda"), ("completed", None))


class SelectionAndIsolationTest(unittest.TestCase):
    def test_selection_is_consumed_once(self):
        jobs = JobRegistry()
        selection_id = jobs.add_selection("C:/media/clip.mp4")
        self.assertEqual(jobs.selection_path(selection_id), "C:/media/clip.mp4")
        self.assertEqual(jobs.selection_path(selection_id, consume=True), "C:/media/clip.mp4")
        self.assertIsNone(jobs.selection_path(selection_id))

    def test_selection_expires(self):
        jobs = JobRegistry()
        selection_id = jobs.add_selection("C:/media/clip.mp4")
        with patch("toolshub_free_srt.jobs.time.monotonic", return_value=10 ** 9):
            self.assertIsNone(jobs.selection_path(selection_id))

    def test_registries_do_not_share_state(self):
        first, second = JobRegistry(), JobRegistry()
        first.reserve_transcription()
        self.assertIsNotNone(second.reserve_transcription())
        complete_transcription(first)
        self.assertIsNone(second.completed_transcription("done"))

    def test_completed_lookup_returns_a_copy(self):
        jobs = JobRegistry()
        complete_transcription(jobs)
        copy = jobs.completed_transcription("done")
        copy["status"] = "failed"
        self.assertEqual(jobs.snapshot("transcription", "done")["status"], "completed")


if __name__ == "__main__":
    unittest.main()

from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest

from scratch import test_app_unit
from toolshub_free_srt import workers
from toolshub_free_srt.capacity import estimate_render_capacity
from toolshub_free_srt.files import public_state


EXPECTED_ENCODERS = (
    ("h264_nvenc", ("-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "20", "-b:v", "0")),
    ("h264_qsv", ("-c:v", "h264_qsv", "-preset", "medium", "-global_quality", "20")),
    ("h264_amf", ("-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "20", "-qp_p", "22")),
    ("libx264", ("-c:v", "libx264", "-preset", "medium", "-crf", "20")),
)
AMF_ARGS = EXPECTED_ENCODERS[2][1]
CPU_ARGS = EXPECTED_ENCODERS[3][1]


@pytest.fixture
def ffmpeg_exe():
    return f"ffmpeg-{uuid4().hex}.exe"


def assert_hardware_probes(run, ffmpeg_exe):
    assert run.call_count == 3
    commands = [call.args[0] for call in run.call_args_list]
    assert [command[command.index("-c:v") + 1] for command in commands] == [
        "h264_nvenc", "h264_qsv", "h264_amf",
    ]
    for command in commands:
        assert command[0] == ffmpeg_exe
        assert "lavfi" in command
        assert "color=size=256x256:duration=0.2" in command
        assert tuple(command[-3:]) == ("-f", "null", "-")


def test_selects_first_available_hardware_encoder_and_caches_it(ffmpeg_exe):
    from toolshub_free_srt import encoders

    results = [SimpleNamespace(returncode=code) for code in (1, 1, 0)]
    with patch.object(encoders.subprocess, "run", side_effect=results) as run:
        assert encoders.select_video_encoder(ffmpeg_exe) == "h264_amf"
        assert_hardware_probes(run, ffmpeg_exe)
        run.reset_mock()
        assert encoders.select_video_encoder(ffmpeg_exe) == "h264_amf"
        run.assert_not_called()


@pytest.mark.parametrize("probe_errors", [False, True], ids=["nonzero", "oserror-and-timeout"])
def test_falls_back_to_libx264_without_probing_it(ffmpeg_exe, probe_errors):
    from toolshub_free_srt import encoders

    results = [SimpleNamespace(returncode=1) for _ in range(3)]
    if probe_errors:
        results[:2] = [OSError("cannot start FFmpeg"), subprocess.TimeoutExpired(ffmpeg_exe, 15)]
    with patch.object(encoders.subprocess, "run", side_effect=results) as run:
        assert encoders.select_video_encoder(ffmpeg_exe) == "libx264"
        assert_hardware_probes(run, ffmpeg_exe)


def test_encoder_table_matches_contract():
    from toolshub_free_srt import encoders

    assert encoders.ENCODERS == EXPECTED_ENCODERS


def assert_command_args(command, args):
    start = command.index(args[0])
    assert tuple(command[start:start + len(args)]) == args


class TestRenderEncoder:
    render_id = "encoder-render"

    @pytest.fixture
    def render(self, ffmpeg_exe):
        app_case = test_app_unit.AppTestCase()
        app_case.setUp()
        try:
            self.runtime = app_case.runtime
            self.source = Path(app_case.uploads, "clip.mp4")
            self.source.write_bytes(b"video")
            app_case.seed_video_task()
            output = Path(self.runtime.OUTPUT_FOLDER)
            subtitle = output / f"{self.render_id}.render.srt"
            subtitle.write_bytes((output / "video-task.srt").read_bytes())
            self.temporary = output / f"{self.render_id}.tmp.mp4"
            self.job = {
                "status": "queued", "progress": 0, "logs": [], "error": None,
                "video_filename": None, "_cancel_event": threading.Event(), "_process": None,
                "_subtitle_path": str(subtitle), "_private_paths": [],
                "_capacity_estimate": estimate_render_capacity(len(b"video"), 1, 640, 480),
            }
            self.runtime.jobs.video_renders[self.render_id] = self.job
            self.temp_existed_at_start = []
            with (
                patch.object(self.runtime, "FFMPEG_EXE", ffmpeg_exe),
                patch.object(workers, "runtime_environment", return_value={}),
                patch.object(workers, "ensure_render_capacity"),
                patch.object(workers, "ensure_render_emergency_capacity"),
                patch.object(workers, "terminate_process_tree"),
            ):
                yield
        finally:
            app_case.tearDown()

    def fake_process(self, returncode, *, cancel=False):
        def stdout():
            yield "out_time_ms=1000\n"
            if cancel:
                self.job["_cancel_event"].set()
            yield "progress=end\n"

        def popen(command, **kwargs):
            self.temp_existed_at_start.append(self.temporary.exists())
            Path(command[-1]).write_bytes(b"partial" if returncode else b"rendered")
            return Mock(stdout=stdout(), wait=Mock(return_value=returncode))

        return popen

    def run_worker(self, *attempts):
        next_attempt = iter(attempts)

        def popen(command, **kwargs):
            return next(next_attempt)(command, **kwargs)

        with patch.object(workers.subprocess, "Popen", side_effect=popen) as spawn:
            workers.video_render_worker(
                self.runtime, self.render_id, "video-task", str(self.source),
                True, "leelawadee-ui", 36,
            )
        return [call.args[0] for call in spawn.call_args_list]

    @pytest.mark.parametrize("encoder_id,args", EXPECTED_ENCODERS, ids=[entry[0] for entry in EXPECTED_ENCODERS])
    def test_uses_selected_encoder_args_and_reports_encoder(self, render, ffmpeg_exe, encoder_id, args):
        with patch.object(workers, "select_video_encoder", return_value=encoder_id) as select:
            command, = self.run_worker(self.fake_process(0))
        select.assert_called_once_with(ffmpeg_exe)
        assert_command_args(command, args)
        assert command.count("-c:v") == 1
        assert_command_args(command, ("-pix_fmt", "yuv420p"))
        assert_command_args(command, ("-movflags", "+faststart"))
        assert_command_args(command, ("-progress", "pipe:1"))
        if encoder_id != "libx264":
            assert "libx264" not in command
            assert "-crf" not in command
        public = public_state(self.job)
        assert public["status"] == "completed"
        assert public["video_encoder"] == encoder_id

    def test_hardware_failure_retries_once_and_skips_failed_encoder(self, render, ffmpeg_exe):
        from toolshub_free_srt import encoders

        results = [SimpleNamespace(returncode=code) for code in (1, 1, 0)]
        with patch.object(encoders.subprocess, "run", side_effect=results) as run:
            hardware, retry = self.run_worker(self.fake_process(1), self.fake_process(0))
            assert_hardware_probes(run, ffmpeg_exe)
            assert_command_args(hardware, AMF_ARGS)
            assert_command_args(retry, CPU_ARGS)
            assert self.temp_existed_at_start == [False, False]
            assert not self.temporary.exists()
            public = public_state(self.job)
            assert public["status"] == "completed"
            assert public["video_encoder"] == "libx264"
            assert sum("h264_amf" in line and "libx264" in line for line in public["logs"]) == 1
            run.reset_mock()
            assert encoders.select_video_encoder(ffmpeg_exe) == "libx264"
            run.assert_not_called()

    @pytest.mark.parametrize("cancel_on_retry", [False, True], ids=["hardware", "retry"])
    def test_cancelling_during_an_attempt_cleans_partial(self, render, cancel_on_retry):
        from toolshub_free_srt import encoders

        results = [SimpleNamespace(returncode=code) for code in (1, 1, 0)]
        attempts = [self.fake_process(1, cancel=not cancel_on_retry)]
        if cancel_on_retry:
            attempts.append(self.fake_process(1, cancel=True))
        with patch.object(encoders.subprocess, "run", side_effect=results):
            commands = self.run_worker(*attempts)
        assert len(commands) == (2 if cancel_on_retry else 1)
        assert_command_args(commands[0], AMF_ARGS)
        if cancel_on_retry:
            assert_command_args(commands[1], CPU_ARGS)
        assert self.job["_cancel_event"].is_set()
        assert public_state(self.job)["status"] == "cancelled"
        assert not self.temporary.exists()

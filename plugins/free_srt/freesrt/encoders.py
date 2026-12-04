"""Video encoder selection and process-lifetime availability cache."""

import subprocess
import threading

from .processes import process_options, runtime_environment


ENCODERS = (
    ("h264_nvenc", ("-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "20", "-b:v", "0")),
    ("h264_qsv", ("-c:v", "h264_qsv", "-preset", "medium", "-global_quality", "20")),
    ("h264_amf", ("-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "20", "-qp_p", "22")),
    ("libx264", ("-c:v", "libx264", "-preset", "medium", "-crf", "20")),
)

_lock = threading.Lock()
_selected = {}
_failed = {}


def select_video_encoder(ffmpeg_exe):
    with _lock:
        if ffmpeg_exe in _selected:
            return _selected[ffmpeg_exe]
        failed = _failed.setdefault(ffmpeg_exe, set())
        for encoder_id, _ in ENCODERS[:-1]:
            if encoder_id in failed:
                continue
            command = [
                ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                "color=size=256x256:duration=0.2", "-c:v", encoder_id, "-f", "null", "-",
            ]
            try:
                result = subprocess.run(
                    command, timeout=15, capture_output=True,
                    env=runtime_environment(None, ffmpeg_exe), **process_options(),
                )
            except Exception:
                continue
            if result.returncode == 0:
                _selected[ffmpeg_exe] = encoder_id
                return encoder_id
        _selected[ffmpeg_exe] = "libx264"
        return "libx264"


def mark_encoder_failed(ffmpeg_exe, encoder_id):
    with _lock:
        _failed.setdefault(ffmpeg_exe, set()).add(encoder_id)
        _selected[ffmpeg_exe] = "libx264"

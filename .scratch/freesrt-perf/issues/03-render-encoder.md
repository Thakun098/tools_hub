# 03 Hardware H.264 encoder for video render, libx264 fallback

Status: open
Type: task
Blocked by: 01 (both touch freesrt/workers.py)

## Evidence (86 s 1080p30 clip, burned-in subtitles, Ryzen 5 3500U + Vega)

| encoder | render time | size | SSIM vs libx264 |
|---|---|---|---|
| libx264 `-preset medium -crf 20` (today) | 43.0 s, 35.9 s | 8.06 MB | reference |
| h264_amf `-quality balanced -rc cqp -qp_i 20 -qp_p 22` | 16.0 s, 16.0 s | 13.05 MB | All 0.9968 |
| h264_amf `-quality quality -rc qvbr` | 32.2 s, 29.4 s | 7.13 MB | All 0.9919 |

Probe `ffmpeg -f lavfi -i color=size=256x256:duration=0.2 -c:v <enc> -f null -`: h264_amf rc 0; h264_nvenc and h264_qsv fail on this machine.

## Contract

1. New module `freesrt/encoders.py` owns encoder choice. It holds an ordered table:
   - `h264_nvenc`: `-c:v h264_nvenc -preset p5 -rc vbr -cq 20 -b:v 0`
   - `h264_qsv`: `-c:v h264_qsv -preset medium -global_quality 20`
   - `h264_amf`: `-c:v h264_amf -quality balanced -rc cqp -qp_i 20 -qp_p 22`
   - `libx264`: `-c:v libx264 -preset medium -crf 20` (always last; never probed)
2. `select_video_encoder(ffmpeg_exe)` probes the hardware entries in order with the lavfi command above (timeout 15 s, no window, same `process_options()`/env helpers the workers use) and returns the first that exits 0, else libx264. The result is cached per ffmpeg path for the process lifetime. Probe errors (OSError, timeout) count as "not available".
3. `video_render_worker` uses the selected encoder's args in place of the hard-coded libx264 args. Everything else in the command stays the same (`-pix_fmt yuv420p`, audio, faststart, progress).
4. If a hardware encode exits non-zero and the job was not cancelled, remove the partial temp file, log one public line saying it is retrying with the CPU encoder, mark that encoder failed in the cache so later renders skip it, and rerun once with libx264. Progress restarts from 0. A failure of libx264 fails the job as today.
5. Cancellation during either attempt ends `cancelled`, never `failed`, and leaves no temp file. Capacity checks keep running on every output line in both attempts.
6. The public job JSON gains `video_encoder` (the encoder id actually used for the finished file).

## Pass criteria

- P1. Unit: probe order and caching. With a fake runner where nvenc fails, qsv fails, amf succeeds, the selection is `h264_amf` and a second call runs no probes. All fail gives `libx264`. OSError/timeout count as failure.
- P2. Unit: the render command for each table entry contains exactly that entry's args and no `libx264` args (except the libx264 entry).
- P3. Unit: hardware attempt exits non-zero, retry with libx264 succeeds, job `completed`, `video_encoder == "libx264"`, one retry log line, temp file absent, and the next selection skips the failed encoder.
- P4. Unit: cancel during the hardware attempt, and during the retry, both end `cancelled` with no temp file and no retry after cancel.
- P5. Real artifact: render the 86 s clip through the dev app on this machine. Job completes with `video_encoder == "h264_amf"`, render wall time ≤ 60% of the libx264 baseline median (39.5 s, so ≤ 23.7 s), output plays (ffprobe: h264, yuv420p, duration within 0.2 s of source), SSIM All ≥ 0.98 against a libx264 render of the same input.
- P6. All existing suites pass.

## Comments

- nvenc/qsv args are not verified on hardware here (no NVIDIA/Intel GPU). The probe plus retry (4) is the safety net.

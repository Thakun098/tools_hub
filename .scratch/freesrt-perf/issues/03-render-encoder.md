# 03 Hardware H.264 encoder for video render, libx264 fallback

Status: resolved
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

## Answer

Done. `freesrt/encoders.py` holds the table, `select_video_encoder` (probes hardware entries in order once per ffmpeg path, under one lock; any probe exception counts as unavailable) and `mark_encoder_failed` (sticky libx264 for that path). `video_render_worker` runs one `run_attempt(encoder_args)` for both attempts, so the cancel check and emergency capacity check run on every line of each; a non-cancelled non-zero hardware exit removes the temp file, logs one public retry line, marks the encoder failed, resets progress and reruns with libx264. `video_encoder` is set only in the completing `jobs.commit`. `processes.process_options()` now adds `CREATE_NO_WINDOW` on Windows, so no child (probe, ffmpeg, whisper) opens a console under the windowless hub; termination uses `taskkill /T /F` and needs no console.

- P1-P4: `scratch/test_render_encoder.py` (11 tests) pass.
- P5: dev hub, 86 s clip, base model transcript, render through the API: completed, `video_encoder == "h264_amf"`, 22.6 s wall including the second upload (limit 23.7 s; libx264 with the same filter: 33.0 s encode alone). ffprobe: h264, yuv420p, 86.215 s vs 86.200 s source. SSIM All 0.9972 vs a libx264 render with the app's own subtitle filter (0.92 against ffmpeg's default subtitle style, which draws different subtitles, so not a fair reference).
- P6: all suites pass (Python 162 + 46, Node, hub 31).
- Code fix round: a non-OSError probe exception failed the render; the attempt cleared `_process` before outer cleanup, leaking ffmpeg on errors. Both fixed.
- Review (gpt-6.2-sol): fix-then-ship. Dismissed: "cancel-induced non-zero exit triggers retry". `jobs.cancel` sets the event before the route kills ffmpeg, so the post-wait cancel check raises first, and `set_active_process` refuses to launch the retry after a cancel. Accepted as a known limit: a cold probe is not cancellable (at most 3 x 15 s once per process; the job still ends cancelled after it). Nit left: `_failed` is redundant with the sticky `_selected` entry.

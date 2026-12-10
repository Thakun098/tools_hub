# 04 whisper thread default

Status: resolved
Type: research
Blocked by: None

## Answer

Hypothesis: physical cores (4) beat logical (8) on this CPU. Rejected.
86 s test clip, Ryzen 5 3500U (4 cores / 8 threads), two runs each:

| model | 4 threads | 8 threads |
|---|---|---|
| ggml-base | 53.1 s, 48.6 s | 38.0 s, 40.0 s |
| ggml-large-v3-turbo | 526.3 s, 507.0 s | 485.8 s, 483.4 s |

The current default `os.cpu_count()` is already the faster choice. No change.

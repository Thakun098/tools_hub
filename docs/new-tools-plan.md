# New tool ideas for ToolsHub

## Context
Hub = Flask host + plugins (`plugins/<id>/plugin.json`, `url_prefix`, `register` entry). Have: FreeSRT (Whisper subtitles), Image Universal Tools, Free TTS (planned/empty). Plugins run in frozen Hub: no 3rd-party pkgs in host, ship own runtime/exe when heavy. Want: more dev + creator/editor tools, all free + commercial-OK licenses (MIT/BSD/Apache/LGPL-dynamic; avoid GPL-bundled, non-commercial models).

## Candidates (license of engine in brackets)

### Creator / editor
1. **Media Converter & Trimmer** — cut, convert, compress video/audio, extract audio, make GIF. [FFmpeg LGPL build, dynamic exe call] Pairs with FreeSRT (burn-in subs).
2. **Background Remover** — fits Image Universal Tools engine. [rembg + u2net/isnet Apache/MIT; avoid BRIA RMBG (non-commercial)]
3. **AI Upscaler** — Real-ESRGAN ncnn-vulkan exe. [BSD-3, model weights BSD]
4. **Auto Silence Cut / Jump-cut** — detect silence, export cut list or trimmed video. [FFmpeg silencedetect]
5. **Thumbnail / Social Size Maker** — resize+crop presets (YT, TikTok, IG), text overlay. [Pillow, HPND]
6. **Vocal / Music Separator** — Demucs. [MIT; heavy, torch runtime]
7. **Color Palette & Font Pairing from image** — pure Python k-means.

### Developer
8. **JSON/YAML/CSV formatter + diff** — stdlib only, tiny.
9. **Regex tester + cron explainer** — stdlib.
10. **Encode/Decode/Hash toolbox** — base64, URL, JWT decode, UUID, hashes. stdlib.
11. **Image → favicon/app icon pack** — all sizes + .ico. [Pillow]
12. **QR / Barcode generator** — [qrcode MIT, vendor].
13. **SVG optimizer / image compressor (WebP/AVIF)** — [Pillow; oxipng MIT exe optional]

## Recommendation (first wave)
- **Media Converter & Trimmer (1)** + **Silence Cut (4)** as one FFmpeg plugin — biggest value for editors, reuses FreeSRT's ffmpeg if bundled.
- **Background Remover (2) + Upscaler (3)** inside existing image_universal_tools (extend, not new plugin).
- **Dev Toolbox (8+9+10+12)** as one light stdlib plugin — cheap, makes hub feel alive.

## User picked (all four) — build order
1. Dev Toolbox (stdlib, fastest win, proves plugin template)
2. Thumbnail/Icon Maker (Pillow — extend image_universal_tools engine)
3. AI Upscale (image_universal_tools; BG removal ALREADY EXISTS there via rembg u2netp/isnet/birefnet — skip)
4. Media Converter + Silence Cutter (new `media_tools` plugin, FFmpeg LGPL exe in runtimes/)
Each = own branch + PR, independent sessions possible.

## Implementation pattern (per new plugin)
- Copy `plugins/free_srt/plugin.json` shape; `__init__.py:register` Blueprint at `url_prefix`.
- Templates/static per plugin; heavy work via subprocess exe in `runtimes/<id>/`.
- Add `THIRD_PARTY_NOTICES.md` + `licenses/` like free_srt.
- Test inside real frozen Hub copy (see memory: no zoneinfo, no 3rd-party pkgs).

## Verification
- Launch hub (`launcher.py`), open each plugin route, run one real file end-to-end, confirm output + license notice present.

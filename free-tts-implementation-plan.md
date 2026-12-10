# FreeTTS — Research and Implementation Plan

> สถานะ: Proposed with license gate  
> วันที่จัดทำ: 2026-08-10  
> เป้าหมาย: วางรากฐาน Tools Hub Plugin สำหรับสร้างเสียงไทยแบบ local-first โดยไม่ผูก Core Hub กับ PyTorch/CUDA dependencies

## 1. ข้อสรุปการเลือกโมเดล

ยังไม่ควรเริ่ม production backend ด้วย IndexTTS2 หรือ JaiTTS ทันที

| Candidate | ภาษาไทย | License ที่ตรวจพบ | ความพร้อมสำหรับ commercial Plugin |
| --- | --- | --- | --- |
| IndexTTS2 | ไม่อยู่ในภาษาทางการ; UI ระบุจีน/อังกฤษ | Bilibili Model Use License ไม่ใช่ MIT และมีข้อกำหนด/threshold เพิ่มเติม | ไม่เลือกสำหรับ FreeTTS ภาษาไทย |
| JaiTTS-v1.0 | รองรับไทยและ Thai-English code-switching | GitHub benchmark code เป็น Apache-2.0 | ยังไม่มี inference code/weights v1.0 ที่ดาวน์โหลดจาก release ทางการใน repo ที่ตรวจ |
| JaiTTS-F5TTS | ไทย/อังกฤษ, zero-shot voice cloning | HF metadata ระบุ Apache-2.0 แต่ model card ระบุ “research and benchmarking only” | **Blocked:** ต้องได้คำยืนยันเป็นลายลักษณ์อักษรก่อนใช้เชิงพาณิชย์ |
| ThonburianTTS | รองรับไทย | Code MIT แต่ weights เป็น CC BY-NC-SA 4.0 | ไม่เหมาะกับ commercial distribution |

ข้อเสนอ: ใช้ชื่อ backend `jaitts_f5` เป็น candidate หลักหลังผ่าน license gate เพราะออกแบบเพื่อภาษาไทยและ license metadata ใกล้ความต้องการที่สุด แต่ Plugin architecture ต้องไม่ผูกกับ backend เดียว

## 2. License gate ที่ต้องปิดก่อน implementation โมเดล

ส่งคำถามถึง JTS AI Team (`jts.ai.team@gmail.com`) และเก็บคำตอบไว้ใน release records:

1. JaiTTS-F5TTS weights ใช้เชิงพาณิชย์และให้ผู้ใช้ดาวน์โหลดผ่านแอปได้หรือไม่
2. Apache-2.0 metadata มีผลเหนือข้อความ “research and benchmarking only” หรือข้อความนั้นเป็นข้อจำกัดเพิ่ม
3. อนุญาต redistribution ของ inference code/derived runtime หรือให้แจกเฉพาะ downloader/adapter
4. มีแผนปล่อย JaiTTS-v1.0 inference code และ weights ภายใต้ license ใด
5. อนุญาต voice cloning จาก reference audio ภายใต้ข้อกำหนดใดบ้าง

หากไม่ได้คำตอบที่ชัดเจน ให้หยุดที่ provider scaffold/benchmark harness และไม่แจก model integration รุ่นนี้

## 3. Product scope รุ่นแรกหลังผ่าน gate

- เป็น Tools Hub Plugin เท่านั้นที่ `plugins/free_tts/`
- ภาษาไทยเป็นหลัก รองรับ Thai-English code-switching เท่าที่ backend ทางการรองรับ
- ผู้ใช้ใส่ข้อความ, reference audio และ transcript ของ reference
- สร้าง WAV ก่อน; MP3/M4A เป็น phase ถัดไป
- เลือกหลายข้อความหรือแบ่ง paragraph เป็น queue; ประมวลผลทีละ job
- pause/cancel รายการเดียวและ cancel all
- output ที่ `outputs/free_tts/`; ไม่เขียนทับและลบ temp ทุก terminal state
- มีปุ่มกลับ Tools Hub
- ไม่ส่งข้อความหรือเสียงออกนอกเครื่อง ยกเว้นการดาวน์โหลด model ที่ผู้ใช้กดเอง
- แสดง consent checkbox ว่าผู้ใช้มีสิทธิ์ใช้/โคลนเสียง reference นั้น

## 4. Architecture

```text
Tools Hub
  └─ FreeTTS adapter + Flask Blueprint
       ├─ upload/reference store
       ├─ sequential synthesis queue
       ├─ fixed model catalog + license gate
       └─ persistent TTS worker process
            └─ TTSBackend interface
                 ├─ JaiTTSF5Backend (เมื่อ license ผ่าน)
                 └─ future Thai backend
```

- ห้าม import Torch/CUDA/Hugging Face stack ใน Hub process
- ใช้ persistent worker แทน one-file process ต่อ job เพื่อลด cold start ของโมเดลขนาดใหญ่
- protocol เป็น versioned JSON over local pipe/stdin; output audio เขียนแบบ temporary + atomic rename
- Base runtime เป็น CPU compatibility หาก benchmark ผ่าน; CUDA runtime เป็น optional pack แยก ไม่รวม Core Hub/Plugin ZIP
- Model files ไม่ bundle และใช้ fixed catalog, HTTPS, exact size, SHA-256, `.part`, cancel และ atomic install
- แยก `code_license`, `weights_license`, `source_url`, `commercial_status` ใน catalog; backend เปิดใช้งานได้เฉพาะ `commercial_status=approved`

## 5. Security and privacy requirements

- JaiTTS-F5TTS ปัจจุบันเป็น `model.pt` ที่ใช้ PyTorch pickle: ห้ามโหลด checkpoint จาก path/URL ที่ผู้ใช้กำหนดเอง
- pin SHA-256 ของ official asset และโหลดด้วย safe/weights-only path หาก framework รองรับ; หากต้อง unpickle ให้ทำเฉพาะ fixed verified artifact ใน isolated worker
- จำกัด reference audio ตาม extension, decoded duration, channels, sample rate และ file size
- normalize audio ใน worker; strip metadata จาก output
- same-origin guard/CSP แบบเดียวกับ Image Universal Tools
- ไม่เก็บ reference audio หลัง job จบ เว้นแต่ผู้ใช้เลือก “บันทึก voice preset” อย่างชัดเจน
- voice preset ต้องอยู่ใน plugin data root, ใช้ opaque ID และลบได้จาก UI

## 6. Implementation phases

### Phase 0 — License and artifact gate

- ขอคำยืนยันจาก JTS AI Team
- บันทึก license text/commit/model revision/asset hash
- ตรวจ transitive licenses ของ F5-TTS, vocoder, tokenizer และ model dependencies
- Exit criterion: legal/commercial status ไม่มีข้อความขัดกัน

### Phase 1 — Backend spike

- สร้าง standalone benchmark harness นอก Plugin package
- ทดสอบ Windows CPU และ NVIDIA CUDA แยกกัน
- วัด first-load time, warm RTF, peak RAM/VRAM, long Thai, ตัวเลข, punctuation และ Thai-English code-switching
- ทดสอบ reference 5–15 วินาทีและข้อความยาวโดย chunk + crossfade
- Exit criterion: ไม่มี crash/leak, เสียงไทยผ่าน human listening checklist และกำหนด minimum hardware ได้

### Phase 2 — Plugin platform/scaffold

- สร้าง `plugin.json`, namespaced adapter package และ writable roots
- ทำ side-effect-light registration; worker/model download เริ่มเมื่อผู้ใช้สั่งเท่านั้น
- สร้าง backend protocol, health/probe, shutdown และ atomic queue registration

### Phase 3 — Model manager and persistent worker

- fixed catalog พร้อม separate code/weights licenses
- explicit download/progress/cancel/verify
- worker lifecycle: lazy start, one model loaded, idle timeout, clean cancel/kill fallback
- CPU/GPU capability probe และ fallback ที่อธิบายให้ผู้ใช้เข้าใจ

### Phase 4 — Thai UI and synthesis queue

- text editor + character estimate
- reference audio drag/drop, playback และ transcript
- speed, seed และ silence trim เฉพาะ setting ที่ backend รองรับจริง
- queue progress/status/error isolation, download output และ open output folder
- consent/privacy/license copy ภาษาไทย

### Phase 5 — Verification and release

- unit tests: validation, output naming, atomic rollback, license gate, model hash
- worker tests: cancellation, crash recovery, malformed response, safe checkpoint path
- audio tests: sample rate/channels/duration/non-silent output; golden Thai phrases แบบ tolerance-based
- browser QA: desktop/mobile/keyboard/accessibility
- packaged Core Hub smoke: manual ZIP install, model download, synthesis, restart/recovery
- `scrutinize` อย่างน้อย 4 รอบก่อน release

## 7. Decisions ที่ต้องยืนยันก่อนเริ่ม FreeTTS implementation

1. ต้องการ voice cloning ตั้งแต่ v1 หรือเริ่มจากเสียง preset ที่มีสิทธิ์ชัดเจนก่อน
2. ยอมรับ Apache-2.0 ได้หรือยืนยันว่าต้องเป็น MIT ทั้ง code และ weights เท่านั้น
3. CPU ต้องเป็น production-supported หรือยอมให้ CPU เป็น compatibility mode และแนะนำ NVIDIA GPU
4. ขนาด model download สูงกว่า 1 GB ยอมรับได้หรือไม่
5. ต้องการ WAV อย่างเดียวใน v1 หรือรวม MP3 ตั้งแต่แรก

## 8. Primary sources

- IndexTTS2 official repository and supported setup: https://github.com/index-tts/index-tts
- IndexTTS2 license: https://github.com/index-tts/index-tts/blob/main/LICENSE
- IndexTTS2 official language list in WebUI: https://github.com/index-tts/index-tts/blob/main/webui.py
- JaiTTS official repository/benchmark and Apache-2.0 code license: https://github.com/JTS-AI-Team/JaiTTS
- JaiTTS-F5TTS model card: https://huggingface.co/JTS-AI/JaiTTS-F5TTS
- JaiTTS paper: https://arxiv.org/abs/2604.27607
- ThonburianTTS code/model license split: https://github.com/biodatlab/thonburian-tts

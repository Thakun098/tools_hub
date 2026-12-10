# Image Universal Tools — Scrutinize Report

> วันที่ตรวจ: 2026-08-10  
> จำนวนรอบ: 4  
> Verdict สุดท้าย: **พร้อมทดสอบ release candidate** — ไม่พบ blocker ที่ยังเปิดอยู่

## Intent และทางเลือกที่ง่ายกว่า

เป้าหมายหนึ่งประโยค: ส่งมอบ Tools Hub Plugin แบบ local-first ที่แปลงภาพและลบพื้นหลังบน CPU ได้ โดยไม่ทำให้ native dependencies ของ Plugin ชนกับ Core Hub

ทางเลือกที่ง่ายกว่า: import Pillow/rembg/ONNX Runtime เข้า process ของ Hub โดยตรงจะลดจำนวนชิ้นส่วน แต่ขัดกับ package-origin/native-dependency isolation ที่ Plugin platform ต้องรักษา จึงเลือก sidecar process และ adapter บางแทน (`plugins/image_universal_tools/__init__.py:26`, `plugins/image_universal_tools/__init__.py:35`)

## รอบ 1 — Architecture และ end-to-end trace

Trace ที่ตรวจ: Hub discovery → adapter registration → runtime paths → Blueprint/API → opaque upload → sequential queue → `image-engine.exe` → atomic output

Finding — **P1 แก้แล้ว:** batch enqueue เดิมอาจลงทะเบียนบาง job และ reserve บาง output ค้างอยู่ ถ้าเกิด exception ระหว่างสร้างหลาย job

- เหตุผล: ผู้ใช้คาดว่าการกดเริ่มหนึ่ง batch จะสำเร็จหรือย้อนกลับทั้งชุด
- วิธีแก้: เตรียม job/reservation ก่อน commit และ rollback `_jobs`, `_order`, `_queue`, reservations และ upload claims ทั้งชุด (`jobs.py:146`, `jobs.py:168`)
- หลักฐาน: regression test จำลอง failure ที่รายการที่สองและยืนยันว่าไม่มี job/reservation ค้าง (`tests/test_api.py:117`)

Verdict รอบ 1: **ผ่านหลังแก้** — sidecar มีเหตุผลรองรับและ registration path ไม่มี partial state ที่ทราบแล้ว

## รอบ 2 — Correctness, failure และ offline contract

Finding — **P1 แก้แล้ว:** การถือว่า model พร้อมใช้จาก file size อย่างเดียวเปิดช่องให้ไฟล์เสียขนาดเท่าเดิมผ่าน Hub และให้ rembg downloader ทำงานตอน inference

- วิธีแก้ฝั่ง Hub: checksum verification cache ผูกกับ size/mtime และบังคับ `is_verified()` ก่อน claim upload (`model_downloads.py:33`, `jobs.py:99`)
- วิธีแก้ฝั่ง engine: ส่ง immutable model integrity data เข้า request แล้วตรวจซ้ำใน sidecar (`jobs.py:253`, `background.py:10`)
- วิธีแก้ network boundary: แทน `pooch.retrieve` ชั่วคราวด้วย local-only resolver ที่รับเฉพาะ path ที่เพิ่งตรวจ ก่อนสร้าง CPU session (`background.py:36`, `background.py:64`)
- หลักฐาน: tests ครอบคลุม same-size corruption และยืนยันว่า downloader เดิมไม่ถูกเรียก (`tests/test_api.py:168`, `tests/test_engine.py:92`)

Verdict รอบ 2: **ผ่านหลังแก้** — งานหนึ่งล้มเหลวไม่หยุดรายการถัดไป, output atomic, และ model network access เกิดจาก explicit download flow เท่านั้น

## รอบ 3 — Security, supply chain และ packaging

Finding A — **P1 แก้แล้ว:** multipart mutation endpoint รับ cross-site POST ได้ แม้ server bind loopback

- วิธีแก้: ปฏิเสธ `Sec-Fetch-Site: cross-site` และ Origin ที่ไม่ตรง request host (`routes.py:28`)
- หลักฐาน: cross-origin upload regression test (`tests/test_api.py:70`)

Finding B — **P1 แก้แล้ว:** model catalog ใช้ upstream MD5 ซึ่งตรวจ corruption ได้แต่ไม่เหมาะเป็น release integrity anchor

- วิธีแก้: คำนวณและ pin SHA-256 ของ official rembg release assets ทั้งสามไฟล์; downloader ตรวจ size + SHA-256 และ publish ด้วย `os.replace` (`model_catalog.json`, `model_downloads.py:152`)

Finding C — **P2 แก้แล้ว:** หน้า Plugin มี inline bootstrap script และไม่มี response hardening

- วิธีแก้: ย้าย base URL ไป `data-base-url`; เพิ่ม CSP, `nosniff`, `DENY` และ no-referrer headers (`templates/image_universal_tools/index.html:9`, `routes.py:16`)

Finding D — **P2 แก้แล้ว:** archive มี notices บาง dependency แต่ไม่มี license text ที่มากับ build environment ครบ

- วิธีแก้: รวม license files จาก Python distribution metadata เป็น `licenses/ENGINE_DEPENDENCY_LICENSES.txt` และให้ distribution allowlist รวมโฟลเดอร์ licenses

Verdict รอบ 3: **ผ่านหลังแก้** — ไม่มี arbitrary URL/SSRF, upload/output ใช้ opaque ID, model/download/archive paths ถูกจำกัด และ packaged smoke โหลด Plugin จาก ZIP จริง

## รอบ 4 — UX, accessibility และ release behavior

Finding A — **P2 แก้แล้ว:** drop zone ประกาศ `role=button` แต่มี `<button>` ซ้อนอยู่ ทำให้ accessibility tree เป็น nested interactive control

- วิธีแก้: drop zone เป็นพื้นที่ drag/drop ธรรมดา และมีปุ่มเลือกไฟล์เพียง control เดียว (`templates/image_universal_tools/index.html:27`, `static/app.js:364`)

Finding B — **P3 แก้แล้ว:** action link เขียนว่า “เปิดไฟล์” แต่ response เป็น attachment download

- วิธีแก้: ใช้ `download` attribute และข้อความ “ดาวน์โหลด” (`static/app.js:330`)

Finding C — **P1 แก้แล้วระหว่าง browser QA:** template ชื่อ `index.html` ชนกับ FreeSRT และ CSS override `[hidden]`; ย้าย template เข้า namespace และบังคับ `[hidden]` รวมถึงจำกัด root overflow

- หลักฐาน: desktop/mobile browser QA ไม่มี console warning/error, desktop ไม่มี horizontal overflow, mobile 390×844 เป็น single column และ queue table scroll ภายใน
- Back navigation: Image Universal Tools และ FreeSRT มีทางกลับ Hub (`plugins/free_srt/templates/index.html:13`)

Finding D — **P1 แก้แล้ว:** one-shot sidecar แตก executable และโหลด ONNX session ใหม่ทุกภาพ ทำให้ batch มี cold start ซ้ำ

- วิธีแก้: ใช้ persistent JSON worker, cache session ตาม model path/size/mtime, restart หลัง cancel/crash และผูก worker กับ Windows Job Object แบบ kill-on-close
- หลักฐาน: executable เดียวประมวลผล request แรก 89.62 วินาทีและ request ที่สอง 0.67 วินาที; cancellation regression test ยืนยันว่า worker ถูกแทนที่และ job ถัดไปทำงานได้

Release verification:

- source/Plugin suite: 21 source tests และ 1 packaged Core Hub smoke ผ่าน รวม 22 tests
- packaged Hub: แตก Plugin ZIP ลง Core Hub release, โหลด adapter/static, upload และ Convert WebP สำเร็จ (`tests/test_packaged_plugin.py:34`)
- executable Remove background: PNG RGBA 128×96, alpha `(0,255)`, EXIF 0, CPUExecutionProvider
- final ZIP SHA-256: `3bf8d69fb78a3658ec5a17a4b9b7badb5231bab3fc20fdcda194679eaac97e08`

Verdict รอบ 4: **ผ่าน** — ไม่มี material mismatch กับ approved concept; sample image/queue rows ใน concept เป็นเพียง illustrative state ส่วน implementation แสดงข้อมูลและสถานะจริง

## Residual risks ที่ยอมรับใน v1

- removal job แรกยังมี cold start 89.62 วินาทีบนเครื่องทดสอบ; worker/session reuse ลด job ถัดไปเหลือ 0.67 วินาที แต่ v2 อาจพิจารณา one-folder build เพื่อลด first load
- job history อยู่ใน memory ของ session และไม่ persist หลังปิด Hub
- model-family license attribution อ้างอิง upstream source repository; ก่อน commercial release ขนาดใหญ่ควรให้ผู้ดูแล release ตรวจ legal notices อีกครั้ง
- warning ของ PyInstaller ต่อ optional `tbb12.dll`, `torch`, `onnx` quantization ไม่อยู่ใน execution path ที่ใช้ และ CPU removal smoke ผ่านจริงแล้ว

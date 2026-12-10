# Image Universal Tools — Implementation Plan

> สถานะ: Implemented and verified  
> วันที่จัดทำ: 2026-08-07  
> เป้าหมาย: เพิ่ม Tools Hub Plugin สำหรับลบพื้นหลังและแปลงไฟล์ภาพแบบ local-first  
> Plugin ID: `image_universal_tools`  
> Plugin directory: `plugins/image_universal_tools/`

---

## 1. Executive summary

Image Universal Tools จะเป็น Tools Hub Plugin เท่านั้น ไม่มี standalone mode และไม่มีการเชื่อมต่อกับระบบ Plugin catalog ของ Hub ผู้ใช้ยังติดตั้ง Plugin ด้วยการดาวน์โหลด ZIP และแตกลง `ToolsHub/plugins/` ตาม contract ปัจจุบัน

รุ่นแรกมีสองความสามารถหลัก:

1. ลบพื้นหลังภาพด้วยโมเดล ONNX บน CPU
2. แปลงภาพนิ่งระหว่าง PNG, JPEG/JPG, WebP, BMP และ TIFF

Conversion ใช้งานได้ทันทีหลังติดตั้ง Plugin ส่วน background removal ต้องให้ผู้ใช้เลือกและดาวน์โหลดโมเดลภายใน Plugin เอง คล้าย model manager ของ FreeSRT การดาวน์โหลดเกิดขึ้นเมื่อผู้ใช้กดเท่านั้น มี progress, cancel, SHA-256 verification และ atomic install

เพื่อรักษา isolation ของ Hub และหลีกเลี่ยง native dependency collision จะไม่ import Pillow, rembg หรือ ONNX Runtime เข้า process ของ Hub โดยตรง แต่จะ build เป็น sidecar executable ชื่อ `image-engine.exe` ที่อยู่ภายใน Plugin และทำงานเป็น subprocess

---

## 2. Confirmed product decisions

### 2.1 Installation and distribution

- เป็น Tools Hub Plugin เท่านั้น
- Source อยู่ที่ `plugins/image_universal_tools/`
- `bundled: false`
- Core Hub ไม่มี Plugin หรือ model ฝังมาด้วย
- ผู้ใช้ติดตั้ง Plugin ด้วยการแตก Plugin ZIP ลง `ToolsHub/plugins/`
- Models ไม่อยู่ใน Plugin ZIP และดาวน์โหลดภายหลังจากหน้า Plugin

### 2.2 Compute

- รุ่นแรกใช้ CPU เป็นหลัก
- ออกแบบ backend interface เผื่อ GPU acceleration
- ยังไม่ bundle CUDA, DirectML, OpenVINO หรือ GPU runtime ใน v1
- Queue ประมวลผลภาพทีละหนึ่ง item เพื่อคุม RAM และ CPU

### 2.3 Supported formats in v1

- PNG
- JPEG / JPG
- WebP
- BMP
- TIFF เฉพาะหน้าแรก

นอกขอบเขต v1:

- Animated GIF/WebP
- Multi-page TIFF
- SVG
- HEIC/HEIF
- AVIF
- RAW camera formats

### 2.4 Output behavior

- Background removal ออกเป็น PNG โปร่งใส
- PNG, WebP และ TIFF เก็บ alpha channel เมื่อ output encoder รองรับ
- JPEG และ BMP ถือเป็น non-alpha output เพื่อให้ผลลัพธ์สม่ำเสมอ
- หาก input/result มี transparency และเลือก JPEG/BMP จะยังไม่อนุญาตให้ Convert จนกว่าผู้ใช้เลือก background color
- Color Picker ใช้ native `<input type="color">`
- Preview ใช้ภาพย่อและ debounce; ห้าม recompute ภาพเต็มระหว่างลาก Picker
- ค่า quality แสดงเฉพาะ format ที่มีความหมาย เช่น JPEG/WebP
- ไม่ resize ภาพใน v1
- ไม่เขียนทับไฟล์เดิม
- ลบ EXIF/XMP/IPTC/comment/text metadata โดยค่าเริ่มต้น
- Apply EXIF orientation ก่อนประมวลผล
- Normalize output ไป sRGB เมื่อทำได้อย่างปลอดภัย

### 2.5 UX and language

- ภาษาไทยเป็นหลัก
- ใช้คำอังกฤษเฉพาะชื่อ format, model, quality และ technical status
- รองรับ drag-and-drop และเลือกหลายไฟล์
- มี preview ของรายการที่เลือก
- ประมวลผลเป็น queue
- ยกเลิกรายการเดียวหรือทั้ง queue ได้
- Item หนึ่งล้มเหลวไม่หยุด item อื่น
- มีปุ่ม `← กลับ Tools Hub`
- เพิ่มปุ่มกลับ Hub ให้ FreeSRT ด้วย โดยแสดงเฉพาะ Hub mode

---

## 3. Architecture decision

### 3.1 Selected design: thin Hub adapter + isolated image engine

```text
ToolsHub.exe / Flask process
  |
  +-- image_universal_tools Blueprint
  |     +-- UI routes
  |     +-- upload/job/model APIs
  |     +-- queue state
  |     +-- model download manager
  |
  +-- subprocess: runtime/image-engine.exe
        +-- Pillow
        +-- rembg integration
        +-- ONNX Runtime CPU
        +-- conversion pipeline
        +-- background-removal pipeline
```

เหตุผล:

- Hub contract ไม่เพิ่ม plugin directory เข้า `sys.path`
- Pillow, NumPy, rembg และ ONNX Runtime มี native binaries และ transitive dependencies จำนวนมาก
- การ import dependencies เหล่านี้ใน Hub process เพิ่มความเสี่ยง package origin collision
- Image parser รับข้อมูลที่ผู้ใช้ควบคุม การแยก subprocess ลด blast radius และทำให้ cancel/timeout ชัดเจนขึ้น
- Plugin ZIP ยังเป็น self-contained โดยไม่ทำให้ Core Hub ใหญ่ขึ้น
- รุ่น GPU ในอนาคตสามารถเปลี่ยน engine build/runtime โดยไม่แก้ Hub loader

### 3.2 Runtime lifecycle

- `register()` สร้าง config, Blueprint และ runtime object เท่านั้น
- ห้ามเริ่ม thread/process ระหว่าง Plugin registration หรือ Blueprint preflight
- Queue worker เริ่มแบบ lazy เมื่อมี job แรก
- Engine process เริ่มแบบ lazy ที่ job แรกและอยู่ต่อเพื่อ reuse PyInstaller extraction/ONNX session; cancel หรือ Hub shutdown จะหยุด worker และ job ถัดไปสร้างใหม่
- หาก Plugin load ล้มเหลว ต้องไม่มี process หรือ thread รั่ว
- Runtime ต้องมี `shutdown()` สำหรับ packaged smoke tests และ future Hub lifecycle integration

---

## 4. Proposed repository structure

```text
plugins/image_universal_tools/
  plugin.json
  __init__.py
  README.md
  THIRD_PARTY_NOTICES.md
  requirements-dev.txt
  ImageUniversalToolsEngine.spec
  build_engine.ps1
  templates/
    index.html
  static/
    styles.css
    app.js
    js/
      api.js
      queue.js
      preview.js
      models.js
  toolshub_image_universal_tools/
    __init__.py
    app_factory.py
    routes.py
    runtime.py
    jobs.py
    uploads.py
    model_catalog.py
    model_downloads.py
    validation.py
  image_engine/
    __init__.py
    cli.py
    protocol.py
    converter.py
    background.py
    image_policy.py
    output_paths.py
  model_catalog.json
  runtime/
    image-engine.exe        # build artifact supplied to plugin packager
  licenses/
    ...
  tests/
    test_manifest.py
    test_conversion.py
    test_image_policy.py
    test_jobs.py
    test_model_downloads.py
    test_api.py
    test_packaged_plugin.py
```

ชื่อ Python package `toolshub_image_universal_tools` ต้องไม่ซ้ำกับ Plugin อื่นตาม Hub contract

---

## 5. Hub path mapping

Plugin ต้องใช้ `HubPaths` เท่านั้นสำหรับ writable data:

| Purpose | HubPaths call | Packaged location |
| --- | --- | --- |
| Preferences/job metadata | `plugin_data(id)` | `data/plugins/image_universal_tools/` |
| Downloaded models | `plugin_models(id)` | `models/image_universal_tools/` |
| Engine/runtime state | `plugin_runtimes(id)` | `runtimes/image_universal_tools/` |
| Uploaded/temp inputs | `plugin_uploads(id)` | `uploads/image_universal_tools/` |
| Completed outputs | `plugin_outputs(id)` | `outputs/image_universal_tools/` |

Plugin source directoryและ `_MEIPASS` ต้องถือเป็น read-only

---

## 6. Manifest draft

```json
{
  "id": "image_universal_tools",
  "name": "Image Universal Tools",
  "description": "ลบพื้นหลังและแปลงไฟล์ภาพแบบ local-first",
  "icon": "IMG",
  "version": "0.1.0",
  "adapter_version": "1.0.0",
  "url_prefix": "/image-tools",
  "entry_point": "__init__:register",
  "python_package": "toolshub_image_universal_tools",
  "bundled": false,
  "distribution": {
    "include": [
      "__init__.py",
      "plugin.json",
      "README.md",
      "THIRD_PARTY_NOTICES.md",
      "licenses/**/*",
      "templates/**/*",
      "static/**/*",
      "toolshub_image_universal_tools/**/*.py",
      "model_catalog.json"
    ],
    "external_files": [
      {
        "environment": "IMAGE_ENGINE_SOURCE",
        "target": "runtime/image-engine.exe"
      }
    ]
  }
}
```

`image_engine/` เป็น source สำหรับ build sidecar และไม่ต้องรวมใน release ZIP ยกเว้นตัดสินใจเผยแพร่ source เพื่อ license compliance

---

## 7. Background-removal model system

### 7.1 User-facing tiers

| Tier | Candidate | UX intent | Default |
| --- | --- | --- | --- |
| Fast | `u2netp` | เร็ว/เบา เหมาะกับ preview และเครื่อง RAM ต่ำ | No |
| Balanced | `isnet-general-use` | งานทั่วไป คุณภาพและเวลาสมดุล | Yes |
| Quality | `birefnet-general` หรือ `birefnet-general-lite` | ขอบละเอียดกว่า ใช้ RAM/เวลามากกว่า | No |

ชื่อ model ข้างต้นเป็น candidate ไม่ใช่ release commitment ต้องผ่าน benchmark, model-license review, checksum verification และ packaged CPU smoke ก่อนล็อก catalog

### 7.2 Model catalog fields

```json
{
  "schema_version": 1,
  "models": [
    {
      "id": "balanced",
      "engine_name": "isnet-general-use",
      "filename": "isnet-general-use.onnx",
      "display_name_th": "Balanced",
      "description_th": "เหมาะกับภาพทั่วไป",
      "download_url": "https://...",
      "sha256": "...",
      "size_bytes": 0,
      "license_id": "REVIEW_REQUIRED",
      "recommended": true
    }
  ]
}
```

### 7.3 Download contract

- ดาวน์โหลดเมื่อผู้ใช้กดเท่านั้น
- URL มาจาก bundled catalog; API ห้ามรับ arbitrary URL จาก browser
- HTTPS เท่านั้น
- Connect/read timeout
- Stream ลง `<filename>.part`
- จำกัดขนาดตาม catalog พร้อม tolerance ที่กำหนด
- รองรับ progress และ cancel
- ตรวจ SHA-256 ก่อน publish
- `os.replace()` จาก `.part` เป็น `.onnx`
- Failed/cancelled download ต้องลบ `.part`
- Probe model ด้วย engine หลังติดตั้งก่อนแสดง Ready
- Model ที่มี hash ผิดหรือ engine เปิดไม่ได้ต้องแสดง Broken และไม่ถูกเลือก
- ห้ามใช้ rembg auto-download โดยไม่ผ่าน download manager ของ Plugin

### 7.4 Session reuse

Engine ต้องสร้าง model session หนึ่งครั้งต่อ batch และ reuse ทุกภาพใน batch เพราะ session initialization มีต้นทุนสูง

### 7.5 GPU extension seam

กำหนด interface ตั้งแต่ v1:

```text
ExecutionBackend
  id
  display_name
  probe()
  providers()
  create_session(model_path)
```

v1 มี `CpuExecutionBackend` เพียงตัวเดียว รุ่นถัดไปจึงเพิ่ม DirectML/CUDA/OpenVINO ได้โดยไม่เปลี่ยน job/API contract

---

## 8. Image input and security policy

### 8.1 Validation order

1. ตรวจ upload size ก่อนส่งเข้า decoder
2. ตรวจ magic bytes และให้ Pillow เปิดด้วย format allowlist เท่านั้น
3. เปรียบเทียบ detected format กับ allowlist ไม่เชื่อ extension/MIME อย่างเดียว
4. Reject truncated image; ห้ามเปิด `LOAD_TRUNCATED_IMAGES`
5. ตรวจ width/height/frame count จาก header
6. จำกัดที่ 50 megapixels
7. TIFF ใช้ frame 0 เท่านั้นและ reject pathological frame/IFD counts
8. Decode ภายใน sidecar process พร้อม timeout
9. Apply `ImageOps.exif_transpose()`
10. สร้าง image object ใหม่และไม่คัดลอก metadata ที่ไม่อนุญาต

### 8.2 Resource limits

- Default maximum: 50,000,000 pixels ต่อภาพ
- File-size limit ต้องกำหนดและทดสอบจากเครื่องเป้าหมายก่อน release; ค่าเริ่มต้นที่เสนอ 200 MB ต่อไฟล์
- หนึ่ง active processing item ต่อ Plugin runtime
- Engine timeout แยก conversion และ background removal
- ก่อนเริ่ม job ตรวจ free disk สำหรับ upload + temp + output
- Output และ temp path ต้อง resolve ให้อยู่ใต้ Hub-owned roots

### 8.3 Subprocess isolation

- Engine รับเฉพาะ absolute paths ที่ Hub สร้างและตรวจว่าอยู่ใต้ upload/output/model roots
- ไม่รับ URL
- ไม่รับ Python expression หรือ shell fragment
- เรียกด้วย argument list; ห้าม `shell=True`
- Cancel ต้อง terminate persistent worker, cleanup temp output และให้ job ถัดไปสร้าง worker ใหม่
- Crash ของ engine ต้องเปลี่ยน item เป็น Failed โดย Hub process ยังอยู่

---

## 9. Conversion pipeline

```text
validated upload
  -> format allowlist
  -> first frame/page
  -> EXIF transpose
  -> color-mode normalization
  -> optional alpha flattening
  -> metadata stripping
  -> sRGB normalization
  -> encode to temporary output
  -> reopen/verify output
  -> atomic publish
```

### 9.1 Format rules

| Target | Mode | Alpha | Settings |
| --- | --- | --- | --- |
| PNG | RGB/RGBA | Preserve | compression level;ไม่แสดงเป็น quality |
| JPEG | RGB | No | quality default 90, optional progressive |
| WebP | RGB/RGBA | Preserve | quality default 90, lossless toggle future |
| BMP | RGB | Treat as No | requires selected background if source has alpha |
| TIFF | RGB/RGBA | Preserve where encoder supports | single-page, Deflate if available |

### 9.2 Filename policy

- Background removal: `photo-no-bg.png`
- Conversion: `photo-converted.webp`
- หากชื่อมีอยู่: `photo-converted-2.webp`, `-3`, ...
- Sanitize basename
- ห้าม path separator, reserved Windows device name หรือ trailing dot/space
- เขียนเป็น `.tmp` แล้ว atomic rename
- ห้าม overwrite แม้มี concurrent request

---

## 10. Queue and cancellation model

### 10.1 Item states

```text
uploading -> queued -> processing -> completed
                  |          |
                  |          +-> failed
                  +------------> cancelled
```

Terminal states: `completed`, `failed`, `cancelled`

### 10.2 Invariants

- Queue เป็น FIFO
- หนึ่ง item processing ต่อ runtime
- ทุก item มี immutable `job_id`, `input_name`, operation และ settings snapshot
- Cancel queued item ลบ upload/temp ทันที
- Cancel active item terminate engine แล้ว cleanup
- Late cancel หลัง completed ห้ามลบ output
- Failure หนึ่ง item ไม่หยุด queue
- API response ห้าม serialize process handles, locks หรือ internal paths ที่ไม่จำเป็น
- Job state อยู่ใน memory ใน v1; crash recovery ไม่อยู่ใน scope

### 10.3 Upload retention

- Browser preview ใช้ client-side object URL
- Upload เริ่มเมื่อผู้ใช้กดเพิ่มเข้า queue/ประมวลผล
- Upload เขียนแบบ stream ลง Hub upload root
- Completed/failed/cancelled item ลบ input และ temp
- เก็บเฉพาะ completed output

---

## 11. Proposed HTTP API

ทุก route อยู่ใต้ manifest prefix `/image-tools`

### 11.1 Page and capability

```text
GET  /image-tools/
GET  /image-tools/api/capabilities
GET  /image-tools/api/preferences
PUT  /image-tools/api/preferences
```

Capabilities ต้องคืน supported formats, alpha support, max pixels, active backend และ model states

### 11.2 Uploads and processing

```text
POST   /image-tools/api/uploads
DELETE /image-tools/api/uploads/<upload_id>
POST   /image-tools/api/jobs
GET    /image-tools/api/jobs
GET    /image-tools/api/jobs/<job_id>
POST   /image-tools/api/jobs/<job_id>/cancel
POST   /image-tools/api/jobs/cancel-all
GET    /image-tools/api/outputs/<job_id>/download
```

แนะนำ upload ทีละไฟล์เพื่อให้ progress/cancel/failure isolation ชัดเจน จากนั้นสร้าง job ด้วย opaque `upload_id`; browser ห้ามส่ง filesystem path

### 11.3 Models

```text
GET  /image-tools/api/models
POST /image-tools/api/models/<model_id>/download
GET  /image-tools/api/models/<model_id>/download
POST /image-tools/api/models/<model_id>/cancel
POST /image-tools/api/models/<model_id>/probe
```

### 11.4 Error shape

```json
{
  "error": {
    "code": "MODEL_NOT_INSTALLED",
    "message": "กรุณาดาวน์โหลดโมเดลก่อนลบพื้นหลัง",
    "details": {}
  }
}
```

กำหนด stable error codes สำหรับ frontend; message ภาษาไทยเปลี่ยนได้แต่ code ต้องไม่เปลี่ยน

---

## 12. Engine protocol

ใช้ persistent local worker: Hub ส่ง path ของ JSON request file ทีละบรรทัดผ่าน stdin และ engine ส่ง JSON response ทีละบรรทัดผ่าน stdout

Example invocation:

```text
image-engine.exe serve
# stdin: C:\...\job-<id>.json
```

Request fields:

```json
{
  "protocol_version": 1,
  "job_id": "...",
  "operation": "convert",
  "input_path": "...",
  "temporary_output_path": "...",
  "target_format": "WEBP",
  "quality": 90,
  "background_color": null,
  "model_path": null,
  "provider": "cpu",
  "limits": {
    "max_pixels": 50000000
  }
}
```

Response:

```json
{"ok":true,"details":{"width":1920,"height":1080,"format":"WEBP"}}
{"ok":false,"error":"..."}
```

Hub ถือ response `ok`, การมี output file และสถานะ worker เป็น contract ร่วมกัน; EOF/crash/malformed JSON ทำให้ item ล้มเหลว ส่วน worker จะถูกสร้างใหม่ใน job ถัดไป

---

## 13. UI design requirements

### 13.1 Main layout

- Header: product name, CPU badge, `← กลับ Tools Hub`
- Operation tabs: `ลบพื้นหลัง` / `แปลงไฟล์`
- Drop zone + multi-file picker
- Selected-item grid/list พร้อม thumbnail, dimensions, format และ size
- Settings panel เปลี่ยนตาม operation
- Queue panel พร้อม status/progress/cancel
- Model panel แสดง Fast/Balanced/Quality
- Output section พร้อม `เปิดโฟลเดอร์` และ download link

### 13.2 Background removal UX

- หากยังไม่มี model: แสดง model guide ก่อนเริ่ม
- Balanced มี badge `แนะนำ`
- แสดงขนาด download, expected speed class, RAM class และ use case
- ห้าม auto-download
- เมื่อ model พร้อม ผู้ใช้เลือก tier จาก dropdown/cards
- Output เป็น PNG transparent เท่านั้นใน v1

### 13.3 Conversion UX

- เลือก target format
- Quality slider แสดงเฉพาะ JPEG/WebP
- เมื่อ target ไม่รองรับ alpha และ input/result มี alpha:
  - แสดง warning
  - เปิด Color Picker
  - ปุ่ม Convert disabled จนเลือกสี
- Picker update thumbnail preview เท่านั้น
- ใช้ `requestAnimationFrame`/debounce ไม่เกินอัตราที่กำหนด
- ไม่สร้าง canvas เท่าภาพเต็มเพื่อ preview

### 13.4 Back-to-Hub behavior

- Image Universal Tools เป็น Plugin-only จึงแสดงปุ่มกลับ Hub เสมอ
- URL ใช้ `/` ไม่ hardcode host/port
- FreeSRT รับ `base_url` อยู่แล้ว:
  - แสดงปุ่มกลับ Hub เมื่อ `base_url` ไม่ว่าง
  - standalone mode ไม่แสดงปุ่ม เพราะ `/` คือหน้า FreeSRT เอง
- เพิ่ม integration test สำหรับ `/srt/` และ `/image-tools/` ว่ามีลิงก์กลับ `/`

---

## 14. Preferences

บันทึกใน `data/plugins/image_universal_tools/preferences.json`

Allowed fields:

- last operation
- last target format
- JPEG/WebP quality
- selected model tier
- selected background color
- preview layout

Rules:

- Validate type/range ทุก field
- Unknown field ถูก ignore
- Corrupt JSON fallback เป็น defaults
- Atomic write
- ห้ามเก็บ input/output absolute path

---

## 15. Dependency and license strategy

### 15.1 Proposed engine dependencies

- Python 3.11 build environment
- Pillow
- rembg library integration
- ONNX Runtime CPU
- dependencies ที่ rembg ต้องใช้และ PyInstaller collect จริง

Pin exact versions และ hashes ใน build lock/constraints file รุ่น release

### 15.2 Release gates

- ตรวจ license ของ rembg code
- ตรวจ license ของ Pillow/ONNX Runtime และ bundled native libraries
- ตรวจ license/redistribution terms ของแต่ละ model แยกกัน
- หาก model license ไม่ชัด ห้ามใส่ URL ใน production catalog
- THIRD_PARTY_NOTICES ต้องระบุ code, runtime, codec libraries และ model source/license
- สร้าง Software Bill of Materials หรืออย่างน้อย dependency inventory ใน release artifacts

---

## 16. Build and packaging

### 16.1 Engine build

```powershell
plugins\image_universal_tools\venv\Scripts\python.exe -m PyInstaller `
  --noconfirm --clean `
  plugins\image_universal_tools\ImageUniversalToolsEngine.spec
```

Engine build ต้องไม่รวม models, user data หรือ test corpus

### 16.2 Plugin package

```powershell
$env:IMAGE_ENGINE_SOURCE = "<absolute path to image-engine.exe>"

.\plugins\free_srt\venv\Scripts\python.exe -m hub.plugin_package `
  .\plugins\image_universal_tools `
  --output-dir .\dist\plugins
```

Expected artifact:

```text
toolshub-plugin-image_universal_tools-0.1.0.zip
```

### 16.3 Archive inspection gate

- Single root `image_universal_tools/`
- มี manifest, adapter, static/templates, engine และ notices
- ไม่มี models
- ไม่มี venv/build/dist/cache/tests/user data
- ไม่มี file เกิน policy โดยไม่ประกาศ
- Deterministic hash เมื่อ inputs เดิม

---

## 17. Test strategy

### 17.1 Unit tests

- Format sniff/allowlist
- 50 MP limit and decompression-bomb behavior
- EXIF transpose
- Metadata stripping
- Alpha preservation and flattening
- JPEG/BMP explicit-color requirement
- Quality normalization
- TIFF first-frame policy
- Filename sanitization and collision suffix
- Atomic output publish
- Model catalog validation
- SHA mismatch/cancel/partial cleanup
- Queue transitions and late cancellation

### 17.2 Engine integration tests

- PNG -> JPEG/WebP/BMP/TIFF
- JPEG/WebP/BMP/TIFF -> PNG
- RGBA round-trip for alpha-capable outputs
- Corrupt/truncated/spoofed-extension inputs
- Engine timeout/crash/non-zero exit
- Background removal with each approved model candidate
- Session reuse across multi-image batch
- Output reopen/verify

### 17.3 Plugin API tests

- Plugin manifest/registration contract
- Writable roots remain isolated
- Upload token cannot escape root
- Job cannot reference another plugin's file
- Cancel queued/active/all
- Failed item does not block next item
- Model download only uses catalog URL
- Stable API error codes
- Back-to-Hub link

### 17.4 Frontend tests

- Drag/drop and multi-select
- Thumbnail object URL cleanup
- Queue rendering
- Picker performance/debounce
- Convert disabled for non-alpha target until color chosen
- Model download progress/cancel
- Thai copy and accessible labels

### 17.5 Packaged smoke

1. Build Core Hub without bundled plugins
2. Install Image Universal Tools ZIP manually
3. Start Hub and confirm Plugin loads at `/image-tools/`
4. Confirm conversion works before any model download
5. Download Balanced model by explicit user action
6. Confirm background removal works offline after download
7. Restart Hub and confirm model remains detected
8. Confirm FreeSRT and Image Universal Tools load together without package/origin/state collision

---

## 18. Implementation phases and gates

### Phase 0 — Baseline and fixture corpus

- Create representative small fixture images for five formats
- Include RGB, RGBA, palette transparency, EXIF orientation and first-frame TIFF
- Add malformed/truncated/spoofed fixtures generated in tests where possible
- Record baseline Hub and FreeSRT tests

Gate: existing Hub and FreeSRT suites remain green

### Phase 1 — Plugin scaffold and Hub integration

- Create manifest, adapter, package, routes and placeholder UI
- Wire all HubPaths roots
- Add `/image-tools/` card to discovery through real manifest only
- Add Back to Hub buttons for new Plugin and FreeSRT
- No engine/model code yet

Gate: atomic registration, isolated paths, packaged Hub smoke

### Phase 2 — Conversion engine

- Implement sidecar protocol
- Implement safe image validation and conversion matrix
- Implement metadata stripping, EXIF transpose, alpha policy and output naming
- Build CPU engine executable

Gate: full conversion matrix and malicious-input policy tests pass

### Phase 3 — Upload, queue and UI

- Implement streamed upload tokens
- Implement sequential queue/cancel/cleanup
- Implement drag/drop, preview, settings and progress UI
- Implement color-picker performance rules

Gate: multi-file queue works; cancellation leaves no temp files

### Phase 4 — Model manager and background removal

- Benchmark candidate Fast/Balanced/Quality models
- Complete license review and checksums
- Implement model catalog/download/probe
- Implement rembg/ONNX CPU backend and session reuse
- Add model guide UI similar to FreeSRT

Gate: explicit-download flow, offline reuse, hash/cancel/failure tests pass

### Phase 5 — Packaging and release readiness

- Pin dependencies
- Build sidecar and Plugin ZIP
- Audit archive contents and notices
- Run packaged coexistence smoke with FreeSRT
- Record artifact SHA-256 and release instructions

Gate: clean-machine manual installation and end-to-end validation pass

### Phase 6 — Future GPU work, not part of v1

- Hardware probe
- Select Execution Provider strategy
- Separate GPU runtime package if needed
- Explicit fallback classification to CPU
- GPU artifact/license/compatibility matrix

---

## 19. Acceptance criteria for v0.1.0

- Plugin installs manually under `ToolsHub/plugins/image_universal_tools/`
- Hub loads it without changing `sys.path`
- FreeSRT and Image Universal Tools coexist
- Back-to-Hub button works in both Plugins; FreeSRT standalone behavior is preserved
- Five v1 formats decode and encode according to matrix
- TIFF processes only frame/page 0
- Batch queue processes sequentially
- Single/all cancellation clean up correctly
- Output never overwrites existing files
- Output metadata is stripped by default
- 50 MP limit is enforced
- Conversion works without installed model
- Model downloads happen only after explicit user action
- Model download verifies size/hash and publishes atomically
- Balanced model is recommended but not auto-downloaded
- Background removal outputs transparent PNG
- No model, user data, cache or build directory is present in Plugin ZIP
- Source, engine, API, frontend and packaged smoke tests pass

---

## 20. Principal risks and mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Native dependency collision | Hub/other Plugin import failures | Sidecar engine process |
| Malicious image parser input | Crash/RCE/resource exhaustion | Format allowlist, limits, subprocess, pinned Pillow |
| Model URL/content changes | Broken or tampered install | Bundled catalog, size, SHA-256, atomic publish |
| Model license ambiguity | Cannot distribute/recommend safely | Per-model release gate |
| Large images exhaust RAM | Hub/engine crash | 50 MP cap, sequential queue, process timeout |
| Alpha silently lost | Incorrect output | Require explicit background color for JPEG/BMP |
| Picker causes UI lag | Poor UX | Native picker, thumbnail-only preview, debounce |
| Cancel leaves files/processes | Disk leaks/locked files | Process-tree termination and terminal cleanup tests |
| Plugin registration starts side effects | Leaked runtime after loader failure | Lazy queue/process start only after requests |

---

## 21. Source references used for the plan

- Tools Hub contract: `hub/PLUGIN_CONTRACT.md`
- Hub writable roots: `hub/app.py`
- Atomic plugin loader: `hub/plugin_loader.py`
- Existing plugin packager: `hub/plugin_package.py`
- FreeSRT adapter/runtime mapping: `plugins/free_srt/__init__.py` and `toolshub_free_srt/app_factory.py`
- rembg official project, CPU/GPU installation, available models and session reuse: https://github.com/danielgatis/rembg
- Pillow image format documentation: https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html
- Pillow EXIF orientation behavior: https://pillow.readthedocs.io/en/stable/reference/ImageOps.html
- Pillow image security guidance: https://pillow.readthedocs.io/en/stable/handbook/security.html
- ONNX Runtime Execution Provider architecture: https://onnxruntime.ai/docs/execution-providers/

---

## 22. Implementation result

Implementation เสร็จเมื่อ 2026-08-10 ที่ `plugins/image_universal_tools/` ตามขอบเขต v1 พร้อม CPU sidecar, explicit model download, sequential queue, Thai UI และ back navigation ของทั้ง Image Universal Tools/FreeSRT

Release artifact:

- `dist/plugins/toolshub-plugin-image_universal_tools-0.1.0.zip`
- SHA-256: `3bf8d69fb78a3658ec5a17a4b9b7badb5231bab3fc20fdcda194679eaac97e08`
- Models ไม่รวมอยู่ใน ZIP
- ตรวจด้วย source tests, executable removal smoke, browser QA และ packaged Core Hub smoke แล้ว

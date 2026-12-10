# Image Universal Tools

Tools Hub Plugin สำหรับลบพื้นหลังและแปลงไฟล์ภาพบนเครื่องผู้ใช้

## รุ่นแรก

- รองรับ PNG, JPEG/JPG, WebP, BMP และ TIFF หน้าแรก
- ลบพื้นหลังเป็น PNG โปร่งใสด้วย CPU
- แปลงไฟล์แบบหลายรายการด้วย queue ทีละงาน
- apply EXIF orientation, แปลงสีเป็น sRGB และลบ metadata โดยค่าเริ่มต้น
- จำกัดภาพไม่เกิน 50 megapixels และไม่เขียนทับไฟล์เดิม
- โมเดล Fast, Balanced และ Quality ดาวน์โหลดเมื่อผู้ใช้สั่งเท่านั้น

## SVG output

- เลือก SVG เป็น format ปลายทางได้ โดยค่าเริ่มต้นฝัง PNG ที่ลบ metadata แล้วในไฟล์ SVG แบบ self-contained รักษาพิกเซล ขนาด และ alpha เดิม แต่การขยายยังเห็นพิกเซลได้
- เลือก “แปลงเป็นเส้นเวกเตอร์” เพื่อ trace ภาพด้วย VTracer บน CPU เหมาะกับโลโก้และภาพวาด รายละเอียดและสีอาจเปลี่ยน รองรับไม่เกิน 4 ล้านพิกเซลโดยไม่ย่อภาพอัตโนมัติ
- โหมดเวกเตอร์รักษาพื้นที่โปร่งใสทั้งหมด แต่ความโปร่งใสบางส่วนจะเป็นสีทึบ เลือกสีพื้นหลังเพื่อผสมสีก่อน trace ได้
- Quality ไม่มีผลกับ SVG ทั้งสองโหมด รองรับสีพื้นหลังและไม่เขียนทับไฟล์เดิมเหมือน format อื่น
- API: `settings: {"format": "SVG", "background": "transparent", "svg_mode": "embedded"}` เปลี่ยน `svg_mode` เป็น `vector` เพื่อ trace
- SVG เป็น output เท่านั้น ไฟล์ input ยังรองรับ PNG, JPEG, WebP, BMP และ TIFF หน้าแรก
- หลังแก้ engine ต้อง build sidecar และ Plugin ZIP ใหม่ตามคำสั่งด้านล่างเพื่อใช้กับแอปที่แพ็กแล้ว

## Development

```powershell
uv venv .\plugins\image_universal_tools\venv --python 3.11
.\plugins\image_universal_tools\venv\Scripts\python.exe -m pip install -r .\plugins\image_universal_tools\requirements-dev.txt
```

Build engine sidecar and Plugin ZIP:

```powershell
.\plugins\image_universal_tools\build_engine.ps1
$env:IMAGE_ENGINE_SOURCE=(Resolve-Path .\plugins\image_universal_tools\dist\image-engine.exe)
.\plugins\image_universal_tools\venv\Scripts\python.exe -m hub.plugin_package .\plugins\image_universal_tools --output-dir .\dist\plugins
```

โมเดลและไฟล์ของผู้ใช้ไม่อยู่ใน Plugin ZIP แต่จัดเก็บผ่าน `HubPaths` เท่านั้น

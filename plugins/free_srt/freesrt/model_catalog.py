"""STT model metadata shown by the API and frontend."""

import os

DEFAULT_PAXA_MODEL_URL = (
    "https://github.com/Thakun098/freesrt-runtimes/releases/download/"
    "paxa-model-freesrt.1/paxa-poopeyasr-50m-int8-freesrt.1.zip"
)
DEFAULT_PAXA_MODEL_SHA256 = (
    "b0466a476d93849e7f0abf766c0f240bc7b0ff1329a38cc21e7cbbd7f22231a3"
)


def _default_paxa_model_artifact():
    url = os.environ.get("FREESRT_PAXA_MODEL_URL", "").strip() or DEFAULT_PAXA_MODEL_URL
    env_sha = os.environ.get("FREESRT_PAXA_MODEL_SHA256", "").strip().lower()
    if env_sha:
        sha256 = env_sha
    elif url == DEFAULT_PAXA_MODEL_URL:
        sha256 = DEFAULT_PAXA_MODEL_SHA256
    else:
        sha256 = ""
    return url, sha256


_PAXA_MODEL_URL, _PAXA_MODEL_SHA256 = _default_paxa_model_artifact()

MODELS_INFO = {
    "ggml-base.bin": {
        "engine": "whisper",
        "name": "Base",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin",
        "sha256": "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe",
        "size": "148 MB",
        "description": "ทำงานเร็วและใช้ทรัพยากรน้อย เหมาะสำหรับทดลองหรือไฟล์เสียงที่ชัดเจน",
        "speed": "เร็วมาก",
        "accuracy": "พื้นฐาน",
        "recommended_for": "ทดลองใช้งาน คลิปสั้น และเครื่องสเปกไม่สูง",
        "memory_hint": "ใช้หน่วยความจำน้อย",
        "badge": "เบาและเร็ว",
    },
    "ggml-small.bin": {
        "engine": "whisper",
        "name": "Small",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin",
        "sha256": "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b",
        "size": "466 MB",
        "description": "สมดุลระหว่างความเร็วและความแม่นยำ เหมาะกับงานทั่วไปบนคอมพิวเตอร์ส่วนใหญ่",
        "speed": "เร็ว",
        "accuracy": "ดี",
        "recommended_for": "งานตัดต่อทั่วไปและคลิปที่เสียงค่อนข้างชัด",
        "memory_hint": "ใช้หน่วยความจำปานกลาง",
        "badge": "เครื่องทั่วไป",
    },
    "ggml-medium.bin": {
        "engine": "whisper",
        "name": "Medium",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-medium.bin",
        "sha256": "6c14d5adee5f86394037b4e4e8b59f1673b6cee10e3cf0b11bbdbee79c156208",
        "size": "1.5 GB",
        "description": "แม่นยำขึ้นสำหรับเสียงที่ฟังยากหรือหลายภาษา แต่ใช้เวลาประมวลผลนานขึ้น",
        "speed": "ปานกลาง",
        "accuracy": "สูง",
        "recommended_for": "งานจริงที่ต้องการความแม่นยำเพิ่มขึ้น",
        "memory_hint": "ควรมี RAM ว่างอย่างน้อยประมาณ 3 GB",
        "badge": "แม่นยำสูง",
    },
    "ggml-large-v3-turbo.bin": {
        "engine": "whisper",
        "name": "Large v3 Turbo",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin",
        "sha256": "1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69",
        "size": "1.6 GB",
        "description": "ความแม่นยำสูงและเร็วกว่า Large v3 เหมาะกับงานภาษาไทยและงานตัดต่อจริง",
        "speed": "ค่อนข้างเร็ว",
        "accuracy": "สูงมาก",
        "recommended_for": "งานภาษาไทยและงานประจำวันบนเครื่องระดับกลางถึงสูง",
        "memory_hint": "ควรมี RAM ว่างอย่างน้อยประมาณ 4 GB",
        "badge": "แนะนำ",
    },
    "ggml-large-v3.bin": {
        "engine": "whisper",
        "name": "Large v3",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3.bin",
        "sha256": "64d182b440b98d5203c4f9bd541544d84c605196c4f7b845dfa11fb23594d1e2",
        "size": "3.1 GB",
        "description": "เน้นความแม่นยำสูงสุด แต่ช้าและใช้ทรัพยากรมาก เหมาะกับงานสำคัญที่ยอมรอได้",
        "speed": "ช้า",
        "accuracy": "สูงสุด",
        "recommended_for": "เสียงยาก งานหลายภาษา และงานที่เน้นคุณภาพ",
        "memory_hint": "ควรมี RAM ว่างอย่างน้อยประมาณ 6 GB",
        "badge": "คุณภาพสูงสุด",
    },
    "paxa-poopeyasr-50m-int8": {
        "engine": "paxa",
        "archive": True,
        "required_files": ["model.int8.safetensors", "config.json"],
        "name": "Paxa PoopeyASR-50M (int8)",
        "url": _PAXA_MODEL_URL,
        "sha256": _PAXA_MODEL_SHA256,
        "size": "49 MB",
        "description": "โมเดลภาษาไทย-อังกฤษขนาดกะทัดรัดจาก Paxa Labs ทำงานบน CPU ได้โดยไม่ต้องใช้การ์ดจอ",
        "speed": "เร็วบน CPU",
        "accuracy": "เด่นภาษาไทยผสมอังกฤษ",
        "recommended_for": "คลิปภาษาไทยที่มีคำศัพท์ภาษาอังกฤษปน และเครื่องที่เน้นใช้งานบน CPU",
        "memory_hint": "ใช้หน่วยความจำน้อย เหมาะกับเครื่องทั่วไป",
        "badge": "ไทย-อังกฤษ เบาเครื่อง",
        "license": "CC BY-SA 4.0",
        "attribution": "Paxa PoopeyASR by Paxa Labs",
        "source_url": "https://huggingface.co/paxalabs/paxa-poopeyasr-50m",
    },
}


def model_download_info(filename, models_info=MODELS_INFO):
    info = dict(models_info[filename])
    if info.get("engine") == "paxa":
        url = os.environ.get("FREESRT_PAXA_MODEL_URL")
        sha256 = os.environ.get("FREESRT_PAXA_MODEL_SHA256")
        if url is not None:
            resolved_url = url.strip() or info.get("url", "")
            info["url"] = resolved_url
            if sha256 is None and resolved_url != DEFAULT_PAXA_MODEL_URL:
                info["sha256"] = ""
        if sha256 is not None:
            info["sha256"] = sha256.strip().lower()
    return info


def is_model_ready(model_folder, filename, models_info=MODELS_INFO):
    info = models_info.get(filename)
    if not info:
        return False
    target = os.path.join(model_folder, filename)
    required_files = info.get("required_files")
    if required_files or info.get("archive"):
        if not os.path.isdir(target):
            return False
        return all(os.path.isfile(os.path.join(target, rel)) for rel in (required_files or ()))
    return os.path.exists(target)

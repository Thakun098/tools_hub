"""STT engine catalog and sidecar runtime discovery helpers."""

import os

from .compute import runtime_manifest
from .model_catalog import MODELS_INFO

ENGINES = {"whisper", "paxa"}
DEFAULT_ENGINE = "whisper"
PAXA_RUNTIME_VERSION = os.environ.get("FREESRT_PAXA_RUNTIME_VERSION", "0.1.0-freesrt.1")

DEFAULT_PAXA_RUNTIME_URL = (
    "https://github.com/Thakun098/freesrt-runtimes/releases/download/"
    f"paxa-{PAXA_RUNTIME_VERSION}/FreeSRT-paxa-cpu-win-x64-{PAXA_RUNTIME_VERSION}.zip"
)
DEFAULT_PAXA_RUNTIME_SHA256 = (
    "05914b9b8d69599c4b12290ff0a1b09e294b66ce0a1766f03659a37e81e2fe4d"
)


def _paxa_runtime_artifact():
    url = os.environ.get("FREESRT_PAXA_RUNTIME_URL", "").strip() or DEFAULT_PAXA_RUNTIME_URL
    env_sha = os.environ.get("FREESRT_PAXA_RUNTIME_SHA256", "").strip().lower()
    if env_sha:
        sha256 = env_sha
    elif url == DEFAULT_PAXA_RUNTIME_URL:
        sha256 = DEFAULT_PAXA_RUNTIME_SHA256
    else:
        sha256 = ""
    size = os.environ.get("FREESRT_PAXA_RUNTIME_SIZE", "").strip() or "ประมาณ 217 MB"
    return {"url": url, "sha256": sha256, "size": size}


ENGINES_INFO = {
    "whisper": {
        "name": "Whisper (whisper.cpp)",
        "description": "รองรับหลายภาษาและเลือกเร่งความเร็วด้วยการ์ดจอ CUDA หรือ Vulkan ได้",
        "hint": "ติดตั้งมาพร้อมโปรแกรมแล้ว",
        "supports_gpu": True,
        "supports_language_selection": True,
        "executable_name": "whisper-cli.exe",
        "license": "MIT",
        "attribution": "whisper.cpp",
        "source_url": "https://github.com/ggml-org/whisper.cpp",
        "commercial_use_allowed": True,
    },
    "paxa": {
        "name": "Paxa ASR (PoopeyASR)",
        "description": "เอนจินถอดเสียงภาษาไทย-อังกฤษขนาดกะทัดรัด ทำงานบน CPU พร้อมรองรับการบูสต์คำศัพท์",
        "hint": "ทำงานบน CPU และรองรับภาษาไทยผสมอังกฤษ",
        "supports_gpu": False,
        "supports_language_selection": False,
        "version": PAXA_RUNTIME_VERSION,
        "executable_name": "freesrt-paxa.exe",
        "license": "CC BY-SA 4.0",
        "attribution": "Paxa PoopeyASR by Paxa Labs",
        "source_url": "https://huggingface.co/paxalabs/paxa-poopeyasr-50m",
        "commercial_use_allowed": True,
        **_paxa_runtime_artifact(),
    },
}


def normalize_engine(value):
    engine = str(value or DEFAULT_ENGINE).strip().lower()
    if engine not in ENGINES:
        raise ValueError(f"ไม่รองรับเอนจินถอดเสียงที่เลือก: {value}")
    return engine


def engine_info(engine):
    engine = normalize_engine(engine)
    info = dict(ENGINES_INFO[engine])
    if engine == "paxa":
        url = os.environ.get("FREESRT_PAXA_RUNTIME_URL")
        sha256 = os.environ.get("FREESRT_PAXA_RUNTIME_SHA256")
        size = os.environ.get("FREESRT_PAXA_RUNTIME_SIZE")
        if url is not None:
            resolved_url = url.strip() or info.get("url", "")
            info["url"] = resolved_url
            if sha256 is None and resolved_url != DEFAULT_PAXA_RUNTIME_URL:
                info["sha256"] = ""
        if sha256 is not None:
            info["sha256"] = sha256.strip().lower()
        if size is not None:
            info["size"] = size.strip() or info.get("size", "")
    return info


def model_engine(model_filename, models_info=MODELS_INFO):
    info = models_info.get(model_filename)
    if not info:
        return DEFAULT_ENGINE
    return info.get("engine", DEFAULT_ENGINE)


def engine_runtime_root(runtimes_folder, engine):
    engine = normalize_engine(engine)
    if engine != "paxa":
        raise ValueError(f"เอนจิน {engine} ไม่ใช้โฟลเดอร์ sidecar runtime แยก")
    return os.path.join(runtimes_folder, engine, PAXA_RUNTIME_VERSION)


def find_engine_executable(root, executable_name):
    if not root or not os.path.isdir(root):
        return None
    target = executable_name.lower()
    for current, _, files in os.walk(root):
        for filename in files:
            if filename.lower() == target:
                return os.path.join(current, filename)
    return None


def installed_engine_runtime(runtimes_folder, engine):
    engine = normalize_engine(engine)
    if engine != "paxa":
        return None
    override = os.environ.get("FREESRT_PAXA_EXE", "").strip()
    if override and os.path.isfile(override):
        root = os.path.dirname(os.path.abspath(override))
        return {
            "engine": "paxa",
            "root": root,
            "executable": os.path.abspath(override),
            "manifest": runtime_manifest(root),
            "version": PAXA_RUNTIME_VERSION,
            "source": "env",
        }
    root = engine_runtime_root(runtimes_folder, "paxa")
    executable = find_engine_executable(root, ENGINES_INFO["paxa"]["executable_name"])
    if not executable:
        return None
    return {
        "engine": "paxa",
        "root": root,
        "executable": executable,
        "manifest": runtime_manifest(root),
        "version": PAXA_RUNTIME_VERSION,
        "source": "installed",
    }

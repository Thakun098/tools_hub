"""Explicit, cancellable and checksum-verified model downloads."""

import hashlib
import os
import ssl
import threading
import time
import urllib.request

from .runtime import RestartPreparedError


class ModelDownloadManager:
    def __init__(self, catalog, model_root, *, hub_tasks=None, plugin_id="image_universal_tools"):
        self.catalog = catalog
        self.model_root = os.path.abspath(model_root)
        self.hub_tasks = hub_tasks
        self.plugin_id = plugin_id
        self._states = {}
        self._cancel_events = {}
        self._verification_cache = {}
        self._restart_prepared = False
        self._lock = threading.RLock()

    def has_active_downloads(self):
        with self._lock:
            return bool(self._cancel_events) or any(
                state.get("status") in {"downloading", "cancelling"}
                for state in self._states.values()
            )

    def close_admission(self):
        with self._lock:
            if self.has_active_downloads():
                return False
            self._restart_prepared = True
            return True

    def reopen_admission(self):
        with self._lock:
            self._restart_prepared = False

    def _report_hub_task(self, model, *, stage, status, progress, cancellable=True):
        if self.hub_tasks is None:
            return
        model_id = model["id"]
        title = f"Download {model.get('tier') or model_id} ({model['file_name']})"
        is_terminal = status in {"completed", "failed", "cancelled"}
        cancel_cb = None if (is_terminal or not cancellable) else (lambda mid=model_id: self.cancel(mid))
        try:
            self.hub_tasks.report(
                self.plugin_id,
                f"model:{model_id}",
                title=title,
                stage=stage,
                status=status,
                progress=progress,
                cancel_callback=cancel_cb,
            )
        except Exception:
            pass

    @staticmethod
    def _checksum_parts(value):
        algorithm, expected = value.split(":", 1)
        if algorithm not in {"md5", "sha256"}:
            raise ValueError("unsupported checksum algorithm")
        return algorithm, expected.lower()

    def _fingerprint(self, path):
        try:
            stat = os.stat(path)
            return stat.st_size, stat.st_mtime_ns
        except OSError:
            return None

    def _verify_model(self, model, *, force=False, remove_invalid=False):
        path = self.catalog.model_path(self.model_root, model)
        fingerprint = self._fingerprint(path)
        if fingerprint is None:
            return False
        with self._lock:
            cached = self._verification_cache.get(model["id"])
        if not force and cached and cached[0] == fingerprint:
            return cached[1]
        valid = fingerprint[0] == int(model["size_bytes"])
        if valid:
            algorithm, expected = self._checksum_parts(model["checksum"])
            digest = hashlib.new(algorithm)
            with open(path, "rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            valid = digest.hexdigest().lower() == expected
        with self._lock:
            self._verification_cache[model["id"]] = (fingerprint, valid)
        if not valid and remove_invalid:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            with self._lock:
                self._verification_cache.pop(model["id"], None)
        return valid

    def _installed(self, model):
        return self._verify_model(model)

    def is_verified(self, model_id):
        return self._verify_model(self.catalog.get(model_id))

    def list_models(self):
        result = []
        with self._lock:
            states = {key: dict(value) for key, value in self._states.items()}
        for model in self.catalog.all():
            public = {key: value for key, value in model.items() if key not in {"url", "checksum"}}
            state = states.get(model["id"], {})
            public.update(
                installed=self._installed(model),
                download_status=state.get("status", "idle"),
                downloaded_bytes=state.get("downloaded_bytes", 0),
                error=state.get("error"),
            )
            result.append(public)
        return result

    def start(self, model_id):
        model = self.catalog.get(model_id)
        with self._lock:
            if self._restart_prepared:
                raise RestartPreparedError("Tools Hub กำลังรีสตาร์ท ไม่สามารถดาวน์โหลดโมเดลได้ในขณะนี้")
            state = self._states.get(model_id)
            if state and state.get("status") == "downloading":
                return
        if self._installed(model):
            return
        with self._lock:
            if self._restart_prepared:
                raise RestartPreparedError("Tools Hub กำลังรีสตาร์ท ไม่สามารถดาวน์โหลดโมเดลได้ในขณะนี้")
            state = self._states.get(model_id)
            if state and state.get("status") == "downloading":
                return
            cancel_event = threading.Event()
            self._cancel_events[model_id] = cancel_event
            self._states[model_id] = {
                "status": "downloading",
                "downloaded_bytes": 0,
                "error": None,
            }
            self._report_hub_task(model, stage="downloading", status="running", progress=0.0)
        thread = threading.Thread(
            target=self._download,
            args=(model, cancel_event),
            name=f"image-model-{model_id}",
            daemon=True,
        )
        thread.start()

    def cancel(self, model_id):
        model = self.catalog.get(model_id)
        with self._lock:
            event = self._cancel_events.get(model_id)
            state = self._states.get(model_id)
            downloaded = state.get("downloaded_bytes", 0) if state else 0
            if event is not None:
                event.set()
                total_bytes = int(model["size_bytes"])
                progress = (downloaded / total_bytes * 100.0) if total_bytes > 0 else 0.0
                self._report_hub_task(model, stage="cancelling", status="cancelling", progress=progress)

    def verify(self, model_id):
        model = self.catalog.get(model_id)
        return self._verify_model(model, force=True, remove_invalid=True)

    def _set_state(self, model_id, **values):
        with self._lock:
            self._states.setdefault(model_id, {}).update(values)

    def _download(self, model, cancel_event):
        model_id = model["id"]
        final_path = self.catalog.model_path(self.model_root, model)
        part_path = final_path + ".part"
        algorithm, expected = self._checksum_parts(model["checksum"])
        digest = hashlib.new(algorithm)
        total_bytes = int(model["size_bytes"])
        downloaded = 0
        progress = 0.0
        last_reported_progress = -1.0
        last_report_time = 0.0
        try:
            if cancel_event.is_set():
                raise InterruptedError("ยกเลิกการดาวน์โหลดแล้ว")
            os.makedirs(self.model_root, exist_ok=True)
            request = urllib.request.Request(
                model["url"],
                headers={"User-Agent": "ToolsHub-ImageUniversalTools/0.1"},
            )
            with urllib.request.urlopen(request, timeout=30, context=ssl.create_default_context()) as response:
                with open(part_path, "wb") as target:
                    while True:
                        if cancel_event.is_set():
                            raise InterruptedError("ยกเลิกการดาวน์โหลดแล้ว")
                        chunk = response.read(1024 * 1024)
                        if cancel_event.is_set():
                            raise InterruptedError("ยกเลิกการดาวน์โหลดแล้ว")
                        if not chunk:
                            break
                        target.write(chunk)
                        digest.update(chunk)
                        downloaded += len(chunk)
                        if downloaded > total_bytes:
                            raise ValueError("ขนาดไฟล์โมเดลเกิน catalog")
                        self._set_state(model_id, downloaded_bytes=downloaded)
                        progress = (downloaded / total_bytes * 100.0) if total_bytes > 0 else 0.0
                        now = time.monotonic()
                        if (
                            progress - last_reported_progress >= 1.0
                            or now - last_report_time >= 0.25
                            or downloaded == total_bytes
                        ):
                            self._report_hub_task(model, stage="downloading", status="running", progress=progress)
                            last_reported_progress = progress
                            last_report_time = now
            if downloaded != total_bytes:
                raise ValueError("ขนาดไฟล์โมเดลไม่ตรงกับ catalog")
            if digest.hexdigest().lower() != expected:
                raise ValueError("checksum ของโมเดลไม่ถูกต้อง")
            os.replace(part_path, final_path)
            fingerprint = self._fingerprint(final_path)
            with self._lock:
                self._verification_cache[model_id] = (fingerprint, True)
                self._cancel_events.pop(model_id, None)
                self._set_state(model_id, status="completed", downloaded_bytes=downloaded, error=None)
                self._report_hub_task(model, stage="completed", status="completed", progress=100.0, cancellable=False)
        except InterruptedError as error:
            with self._lock:
                self._cancel_events.pop(model_id, None)
                self._set_state(model_id, status="cancelled", error=str(error))
                self._report_hub_task(model, stage="cancelled", status="cancelled", progress=progress, cancellable=False)
        except Exception as error:
            with self._lock:
                self._cancel_events.pop(model_id, None)
                self._set_state(model_id, status="failed", error=str(error))
                self._report_hub_task(model, stage="failed", status="failed", progress=progress, cancellable=False)
        finally:
            try:
                os.remove(part_path)
            except FileNotFoundError:
                pass
            with self._lock:
                self._cancel_events.pop(model_id, None)

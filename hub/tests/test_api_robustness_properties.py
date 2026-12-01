import json
import logging
import os
import sys
import tempfile
import unittest
import uuid

from hypothesis import HealthCheck, given, settings, strategies as st

from hub.app import HubPaths, PROJECT_ROOT, create_app

logging.disable(logging.CRITICAL)

json_scalars = st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=20)
json_values = st.recursive(
    json_scalars,
    lambda children: st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=10), children, max_size=4),
    max_leaves=12,
)
non_object_json = json_values.filter(lambda value: not isinstance(value, dict))
non_string_json = json_values.filter(lambda value: not isinstance(value, str))
PROPERTY = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])

JSON_ROUTES = [
    ("POST", "/srt/api/models/download"),
    ("PUT", "/srt/api/glossary"),
    ("PUT", "/srt/api/preferences"),
    ("PUT", "/srt/api/editor-backup"),
    ("POST", "/image-tools/api/jobs"),
    ("POST", "/image-tools/api/uploads/discard"),
]


class ApiRobustnessProperties(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime_root = tempfile.mkdtemp(prefix="hub-props-")
        paths = HubPaths(
            PROJECT_ROOT,
            cls.runtime_root,
            os.path.join(PROJECT_ROOT, "plugins"),
            os.path.join(cls.runtime_root, "external_plugins"),
        )
        cls.app = create_app({"TESTING": True, "PROPAGATE_EXCEPTIONS": False, "HUB_PATHS": paths})
        cls.client = cls.app.test_client()
        cls.srt_runtime = next(
            module for name, module in sys.modules.items()
            if name.startswith("toolshub_plugins.free_srt.runtime_")
            and getattr(module, "OUTPUT_FOLDER", "").startswith(cls.runtime_root)
        )

    def send(self, method, url, payload):
        return self.client.open(url, method=method, data=json.dumps(payload), content_type="application/json")

    def completed_task(self):
        task_id = str(uuid.uuid4())
        with open(os.path.join(self.srt_runtime.OUTPUT_FOLDER, f"{task_id}.srt"), "w", encoding="utf-8") as srt:
            srt.write("1\n00:00:00,000 --> 00:00:01,000\nhello\n")
        with self.srt_runtime.state_lock:
            self.srt_runtime.transcriptions[task_id] = {"status": "completed", "srt_filename": f"{task_id}.srt"}
        return task_id

    @PROPERTY
    @given(route=st.sampled_from(JSON_ROUTES), payload=non_object_json)
    def test_non_object_json_body_is_a_client_error(self, route, payload):
        status = self.send(*route, payload).status_code
        self.assertEqual(status, 400) if payload else self.assertIn(status, {200, 400})

    @PROPERTY
    @given(route=st.sampled_from(JSON_ROUTES), payload=st.dictionaries(st.text(max_size=12), json_values, max_size=5))
    def test_any_json_object_body_never_crashes(self, route, payload):
        self.assertLess(self.send(*route, payload).status_code, 500)

    @PROPERTY
    @given(filename=non_string_json)
    def test_model_download_rejects_non_string_filename(self, filename):
        self.assertEqual(self.send("POST", "/srt/api/models/download", {"filename": filename}).status_code, 400)

    @PROPERTY
    @given(entries=json_values)
    def test_glossary_save_never_crashes(self, entries):
        self.assertIn(self.send("PUT", "/srt/api/glossary", {"entries": entries}).status_code, {200, 400})

    @PROPERTY
    @given(content=non_string_json)
    def test_subtitle_save_rejects_non_text_content(self, content):
        task_id = self.completed_task()
        self.assertEqual(self.send("PUT", f"/srt/api/subtitles/{task_id}", {"content": content}).status_code, 400)

    @PROPERTY
    @given(content=st.text(max_size=200))
    def test_subtitle_save_of_any_text_never_crashes(self, content):
        task_id = self.completed_task()
        self.assertIn(self.send("PUT", f"/srt/api/subtitles/{task_id}", {"content": content}).status_code, {200, 400})


if __name__ == "__main__":
    unittest.main()

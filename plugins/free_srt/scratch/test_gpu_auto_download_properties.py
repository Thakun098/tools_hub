import os
import shutil
import subprocess
import sys

import pytest
from hypothesis import given, strategies as st

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from freesrt.settings import normalize_preferences

HERE = os.path.dirname(os.path.abspath(__file__))
json_values = st.none() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=10) | st.lists(st.integers(), max_size=3)


@given(st.booleans(), st.booleans())
def test_auto_download_flag_is_stored_and_overrides_existing(enabled, existing):
    result = normalize_preferences({"gpu_auto_download": enabled}, {}, {"gpu_auto_download": existing})
    assert result["gpu_auto_download"] is enabled


@given(json_values)
def test_auto_download_flag_rejects_non_boolean(value):
    with pytest.raises(ValueError):
        normalize_preferences({"gpu_auto_download": value}, {}, {})


@given(st.booleans())
def test_other_preference_updates_keep_auto_download_flag(enabled):
    result = normalize_preferences({"theme": "dark"}, {}, {"gpu_auto_download": enabled})
    assert result["gpu_auto_download"] is enabled


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required for the UI property")
def test_ui_auto_download_target_properties():
    run = subprocess.run(["node", os.path.join(HERE, "gpu_auto_download.property.mjs")], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr

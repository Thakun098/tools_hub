import math
import os
import re
import sys

import pytest
from hypothesis import given, strategies as st

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from freesrt.subtitle_style import SUBTITLE_FONTS, build_subtitle_filter, normalize_subtitle_style

FONT = next(iter(SUBTITLE_FONTS))
valid_sizes = st.floats(min_value=0.5, max_value=1e12, allow_nan=False, allow_infinity=False)
non_finite = st.sampled_from([math.inf, -math.inf, math.nan, "inf", "-inf", "nan", "Infinity", "1e309"])
below_minimum = st.floats(max_value=0.5, exclude_max=True, allow_nan=False, allow_infinity=False)


@given(valid_sizes)
def test_any_positive_finite_size_is_accepted_without_upper_limit(size):
    assert normalize_subtitle_style(FONT, size)["font_size"] == round(size, 2)


@given(st.one_of(non_finite, below_minimum))
def test_non_finite_or_below_minimum_size_is_rejected(size):
    with pytest.raises(ValueError):
        normalize_subtitle_style(FONT, size)


@given(valid_sizes)
def test_filter_font_size_is_always_finite_and_at_least_the_minimum(size):
    font_size = re.search(r"FontSize=([^,]+),", build_subtitle_filter("a.srt", FONT, size)).group(1)
    assert math.isfinite(float(font_size))
    assert float(font_size) == pytest.approx(round(size, 2))


@given(non_finite)
def test_filter_never_built_from_non_finite_size(size):
    with pytest.raises(ValueError):
        build_subtitle_filter("a.srt", FONT, size)

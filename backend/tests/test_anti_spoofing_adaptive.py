from __future__ import annotations

import os
import sys

import numpy as np

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.anti_spoofing.cnn_mask import _normalize_exposure_for_cnn
from app.anti_spoofing.config import DEFAULT_CONFIG
from app.anti_spoofing.screen_replay import analyze_screen_replay


def _textured_bgr_frame(bg_bgr: tuple[int, int, int], roi_bgr: tuple[int, int, int]) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    rng = np.random.default_rng(42)
    frame = np.zeros((240, 240, 3), dtype=np.uint8)
    for c in range(3):
        frame[:, :, c] = bg_bgr[c]
    roi_bbox = (60, 60, 180, 180)
    for c in range(3):
        frame[60:180, 60:180, c] = roi_bgr[c]
    noise = rng.integers(-6, 7, size=frame.shape, dtype=np.int16)
    frame = np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    return frame, roi_bbox


def test_cool_ambient_room_lighting_does_not_false_deny():
    # Both room background and face share cool 6500K LED / night tint (blue_cast_ratio ~ 1.33)
    frame, roi_bbox = _textured_bgr_frame(bg_bgr=(160, 120, 120), roi_bgr=(160, 120, 120))
    res = analyze_screen_replay(frame, roi_bbox, DEFAULT_CONFIG)
    assert res.passed is True


def test_localized_screen_blue_backlight_still_fails():
    # Warm/neutral room background, but localized blue phone/tablet screen in face ROI
    frame, roi_bbox = _textured_bgr_frame(bg_bgr=(110, 125, 130), roi_bgr=(175, 120, 115))
    res = analyze_screen_replay(frame, roi_bbox, DEFAULT_CONFIG)
    assert res.passed is False
    assert "blue color cast" in res.reason


def test_auto_gamma_normalizes_extreme_lighting_and_preserves_normal():
    roi = (40, 40, 120, 120)

    dim = np.full((160, 160, 3), 25, dtype=np.uint8)
    dim_out = _normalize_exposure_for_cnn(dim, roi)
    assert float(np.mean(dim_out)) > float(np.mean(dim))

    bright = np.full((160, 160, 3), 230, dtype=np.uint8)
    bright_out = _normalize_exposure_for_cnn(bright, roi)
    assert float(np.mean(bright_out)) < float(np.mean(bright))

    normal = np.full((160, 160, 3), 125, dtype=np.uint8)
    normal_out = _normalize_exposure_for_cnn(normal, roi)
    assert normal_out is normal

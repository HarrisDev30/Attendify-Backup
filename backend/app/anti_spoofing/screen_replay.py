from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .config import AntiSpoofingConfig
from .texture_print import compute_native_fft_peak_z


@dataclass
class ScreenAnalysisResult:
    passed: bool
    score: float
    moire_luma_z: float
    moire_chroma_z: float
    blue_cast_ratio: float
    screen_glare_ratio: float
    reason: str


def _detect_axis_scanlines_z(channel: np.ndarray) -> float:
    """
    Detect LCD/OLED vertical subpixel columns & horizontal scanline bars along FFT axes.
    Standard radial masking skips axes; digital displays strongly spike near fx=0 or fy=0.
    """
    h, w = channel.shape[:2]
    s = min(128, h, w)
    if s < 32:
        return 0.0
    cy, cx = h // 2, w // 2
    y1 = max(0, cy - s // 2)
    x1 = max(0, cx - s // 2)
    crop = channel[y1 : y1 + s, x1 : x1 + s].astype(np.float32)
    crop = crop - float(np.mean(crop))
    win = np.outer(np.hanning(s), np.hanning(s)).astype(np.float32)
    mag = np.log1p(np.abs(np.fft.fftshift(np.fft.fft2(crop * win))))

    mid = s // 2
    yy, xx = np.ogrid[:s, :s]
    dist = np.sqrt((yy - mid) ** 2 + (xx - mid) ** 2)
    # Inspect narrow strips along vertical & horizontal axes outside DC center
    axis_band = ((np.abs(yy - mid) <= 2) | (np.abs(xx - mid) <= 2)) & (dist >= s * 0.14) & (dist <= s * 0.46)
    vals = mag[axis_band]
    if vals.size < 12:
        return 0.0
    med = float(np.median(vals))
    mad = float(np.median(np.abs(vals - med))) * 1.4826 + 1e-6
    return float((np.max(vals) - med) / mad)


def analyze_screen_replay(
    frame: np.ndarray,
    roi_bbox: tuple[int, int, int, int],
    config: AntiSpoofingConfig,
) -> ScreenAnalysisResult:
    """
    Passive defense against digital screen & video replay attacks (phones, tablets, monitors):
    1. Moire interference & display scanline detection via luminance + chrominance FFT
    2. LCD/OLED backlight blue-channel color cast & narrow-band chromatic distortion
    3. Screen reflection / glare uniformity check
    """
    x1, y1, x2, y2 = roi_bbox
    roi = frame[y1:y2, x1:x2]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)

    # Chrominance difference (B-R & Cb-Cr) highlights RGB phosphor subpixel moire cleanly
    # while ignoring normal skin grayscale features like glasses/eyebrows/beards.
    b_f = roi[:, :, 0].astype(np.float32)
    g_f = roi[:, :, 1].astype(np.float32)
    r_f = roi[:, :, 2].astype(np.float32)
    b_minus_r = b_f - r_f
    g_minus_r = g_f - r_f

    moire_luma_z = max(compute_native_fft_peak_z(gray), _detect_axis_scanlines_z(gray))
    moire_chroma_z = max(
        compute_native_fft_peak_z(b_minus_r),
        compute_native_fft_peak_z(g_minus_r),
        _detect_axis_scanlines_z(b_minus_r),
    )

    # Screen backlight cool blue-cast dominance & artificial highlight clipping
    mean_b = float(np.mean(b_f))
    mean_rg = 0.5 * float(np.mean(r_f) + np.mean(g_f))
    blue_cast_ratio = float(mean_b / (mean_rg + 1e-6))

    # Compare against surrounding frame background so cool room LEDs / evening light
    # don't false-trigger when both face and background share the same ambient tint.
    fh, fw = frame.shape[:2]
    bg_mask = np.ones((fh, fw), dtype=bool)
    bg_mask[y1:y2, x1:x2] = False
    bg_pixels = int(np.count_nonzero(bg_mask))
    if bg_pixels >= max(256, int(0.15 * fh * fw)):
        bg_bgr = frame[bg_mask].astype(np.float32)
        bg_mean_b = float(np.mean(bg_bgr[:, 0]))
        bg_mean_rg = 0.5 * float(np.mean(bg_bgr[:, 2]) + np.mean(bg_bgr[:, 1]))
        bg_blue_cast = float(bg_mean_b / (bg_mean_rg + 1e-6))
        localized_blue_delta = blue_cast_ratio - bg_blue_cast
    else:
        localized_blue_delta = blue_cast_ratio - 1.0

    hsv = cv2.cvtColor(cv2.resize(roi, (112, 112), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
    # Screen glare tends to blow out large bright areas with cool blue/cyan tint or white clipping
    screen_glare_mask = (hsv[:, :, 2] >= 242).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    broad_screen_glare = cv2.morphologyEx(screen_glare_mask, cv2.MORPH_OPEN, kernel)
    screen_glare_ratio = float(np.mean(broad_screen_glare > 0))

    reasons: list[str] = []
    if moire_luma_z > config.max_moire_luma_peak_z:
        reasons.append(f"moire luminance grid detected (z={moire_luma_z:.2f})")
    if moire_chroma_z > config.max_moire_chroma_peak_z:
        reasons.append(f"LCD/OLED chromatic subpixel pattern detected (z={moire_chroma_z:.2f})")

    has_corroborating_screen_cue = (
        localized_blue_delta > 0.12
        or moire_luma_z > config.max_moire_luma_peak_z * 0.85
        or moire_chroma_z > config.max_moire_chroma_peak_z * 0.85
        or screen_glare_ratio > config.max_screen_glare_ratio * 0.75
    )
    if blue_cast_ratio > config.max_blue_cast_ratio and has_corroborating_screen_cue:
        reasons.append(f"digital backlight blue color cast (ratio={blue_cast_ratio:.2f})")
    if screen_glare_ratio > config.max_screen_glare_ratio:
        reasons.append(f"screen specular washout detected (ratio={screen_glare_ratio:.2f})")

    moire_pen = max(
        float(np.clip((moire_luma_z - config.max_moire_luma_peak_z) / 3.0, 0.0, 1.0)),
        float(np.clip((moire_chroma_z - config.max_moire_chroma_peak_z) / 2.5, 0.0, 1.0)),
    )
    cast_pen = (
        float(np.clip((blue_cast_ratio - config.max_blue_cast_ratio) / 0.25, 0.0, 1.0))
        if has_corroborating_screen_cue
        else 0.0
    )
    glare_pen = float(np.clip((screen_glare_ratio - config.max_screen_glare_ratio) / 0.2, 0.0, 1.0))

    score = float(np.clip(1.0 - max(moire_pen, cast_pen, glare_pen), 0.0, 1.0))
    return ScreenAnalysisResult(
        passed=len(reasons) == 0,
        score=score,
        moire_luma_z=moire_luma_z,
        moire_chroma_z=moire_chroma_z,
        blue_cast_ratio=blue_cast_ratio,
        screen_glare_ratio=screen_glare_ratio,
        reason="; ".join(reasons) if reasons else "ok",
    )


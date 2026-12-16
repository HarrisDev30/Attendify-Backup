from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
import onnxruntime as ort

from .config import AntiSpoofingConfig

_MODEL_LOCK = threading.Lock()
_MINIFASNET_SESSION: ort.InferenceSession | None = None
_MINIFASNET_META: tuple[str, str, tuple[int, int]] | None = None
_IF_LIVENESS_ADAPTER: Any = None


@dataclass
class CnnMaskResult:
    passed: bool
    score: float
    minifasnet_score: float | None
    insightface_live_score: float | None
    skin_cr_std: float
    seam_ratio: float
    reason: str


def _get_onnx_providers() -> list[str]:
    available = ort.get_available_providers()
    preferred = ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
    valid = [p for p in preferred if p in available]
    return valid or ["CPUExecutionProvider"]


def _get_minifasnet_session(model_path: str) -> tuple[ort.InferenceSession | None, tuple[str, str, tuple[int, int]] | None]:
    global _MINIFASNET_SESSION, _MINIFASNET_META
    if _MINIFASNET_SESSION is not None and _MINIFASNET_META is not None:
        return _MINIFASNET_SESSION, _MINIFASNET_META
    if not model_path or not os.path.isfile(model_path):
        return None, None
    with _MODEL_LOCK:
        if _MINIFASNET_SESSION is not None and _MINIFASNET_META is not None:
            return _MINIFASNET_SESSION, _MINIFASNET_META
        ort.set_default_logger_severity(3)
        sess = ort.InferenceSession(model_path, providers=_get_onnx_providers())
        in_cfg = sess.get_inputs()[0]
        out_cfg = sess.get_outputs()[0]
        shape = in_cfg.shape
        ih = int(shape[2]) if len(shape) >= 4 and isinstance(shape[2], int) else 80
        iw = int(shape[3]) if len(shape) >= 4 and isinstance(shape[3], int) else 80
        _MINIFASNET_SESSION = sess
        _MINIFASNET_META = (in_cfg.name, out_cfg.name, (ih, iw))
        return _MINIFASNET_SESSION, _MINIFASNET_META


def _get_insightface_liveness_adapter(model_path: str) -> Any:
    global _IF_LIVENESS_ADAPTER
    if _IF_LIVENESS_ADAPTER is not None:
        return _IF_LIVENESS_ADAPTER
    if not model_path or not os.path.isfile(model_path):
        return None
    with _MODEL_LOCK:
        if _IF_LIVENESS_ADAPTER is not None:
            return _IF_LIVENESS_ADAPTER
        try:
            from insightface.addons.liveness import Liveness
            _IF_LIVENESS_ADAPTER = Liveness(model_file=model_path, providers=_get_onnx_providers())
            return _IF_LIVENESS_ADAPTER
        except Exception:
            return None


def crop_padded_box(
    frame: np.ndarray,
    roi_bbox: tuple[int, int, int, int],
    scale: float,
    *,
    square: bool = False,
) -> np.ndarray:
    """
    Extract a scale-expanded context crop around face_bbox (e.g. 2.7x for MiniFASNet)
    to capture mask boundaries, jawline seams, ear/neck transitions, and bezel edges.
    When `square=True`, preserves square geometry via edge replication if near frame borders.
    """
    src_h, src_w = frame.shape[:2]
    x1, y1, x2, y2 = roi_bbox
    bw = max(x2 - x1, 1)
    bh = max(y2 - y1, 1)
    cx = x1 + bw / 2.0
    cy = y1 + bh / 2.0

    if square:
        side = max(bw, bh) * scale
        half = side / 2.0
        ix1 = int(round(cx - half))
        iy1 = int(round(cy - half))
        ix2 = int(round(cx + half))
        iy2 = int(round(cy + half))
        pl = max(0, -ix1)
        pt = max(0, -iy1)
        pr = max(0, ix2 - src_w)
        pb = max(0, iy2 - src_h)
        vx1 = max(0, ix1)
        vy1 = max(0, iy1)
        vx2 = min(src_w, ix2)
        vy2 = min(src_h, iy2)
        sub = frame[vy1:vy2, vx1:vx2]
        if sub.size == 0:
            return frame[y1:y2, x1:x2]
        if pl or pt or pr or pb:
            return cv2.copyMakeBorder(sub, pt, pb, pl, pr, cv2.BORDER_REPLICATE)
        return sub

    eff_scale = min((src_h - 1) / float(bh), (src_w - 1) / float(bw), scale)
    new_w = bw * eff_scale
    new_h = bh * eff_scale

    px1 = max(0, int(cx - new_w / 2.0))
    py1 = max(0, int(cy - new_h / 2.0))
    px2 = min(src_w - 1, int(cx + new_w / 2.0))
    py2 = min(src_h - 1, int(cy + new_h / 2.0))

    crop = frame[py1 : py2 + 1, px1 : px2 + 1]
    if crop.size == 0:
        return frame[y1:y2, x1:x2]
    return crop


def _run_minifasnet(frame: np.ndarray, roi_bbox: tuple[int, int, int, int], config: AntiSpoofingConfig) -> float | None:
    sess, meta = _get_minifasnet_session(config.minifasnet_model_path)
    if sess is None or meta is None:
        return None
    in_name, out_name, (ih, iw) = meta
    padded = crop_padded_box(frame, roi_bbox, config.minifasnet_scale, square=True)
    resized = cv2.resize(padded, (iw, ih), interpolation=cv2.INTER_AREA).astype(np.float32)
    tensor = np.ascontiguousarray(resized.transpose(2, 0, 1)[None], dtype=np.float32)
    logits = sess.run([out_name], {in_name: tensor})[0]
    shifted = logits - np.max(logits, axis=1, keepdims=True)
    probs = np.exp(shifted) / np.sum(np.exp(shifted), axis=1, keepdims=True)
    # Silent-Face MiniFASNet class index 1 = real human face
    return float(probs[0, 1])


def _inspect_mask_seam_and_skin(
    frame: np.ndarray,
    roi_bbox: tuple[int, int, int, int],
) -> tuple[float, float]:
    """
    Analyze subsurface skin chromaticity variance (Cr) and mask boundary seam ratio
    using the inner face and a padded perimeter ring.
    """
    x1, y1, x2, y2 = roi_bbox
    inner_roi = frame[y1:y2, x1:x2]
    ycrcb = cv2.cvtColor(cv2.resize(inner_roi, (96, 96), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2YCrCb)
    # Center skin patch (cheeks + nose) exhibits natural vascular Cr/Cb variance in real skin
    center_cr = ycrcb[24:72, 24:72, 1].astype(np.float32)
    skin_cr_std = float(np.std(center_cr))

    # Padded crop boundary seam check: compare gradient magnitude along bbox perimeter vs inner cheeks
    padded = crop_padded_box(frame, roi_bbox, 1.35)
    p_gray = cv2.cvtColor(cv2.resize(padded, (112, 112), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    grad = np.abs(cv2.Laplacian(p_gray, cv2.CV_32F))

    inner_energy = float(np.mean(grad[28:84, 28:84])) + 1e-3
    # Perimeter ring between padded boundary (1.0x..1.35x) and cheek core
    mask = np.ones((112, 112), dtype=bool)
    mask[22:90, 22:90] = False
    ring_energy = float(np.mean(grad[mask]))
    seam_ratio = float(ring_energy / inner_energy)
    return skin_cr_std, seam_ratio


def _normalize_exposure_for_cnn(frame: np.ndarray, roi_bbox: tuple[int, int, int, int]) -> np.ndarray:
    """
    Apply mild gamma normalization for extreme dim or bright lighting before CNN liveness
    inference, keeping normal-lighting frames untouched.
    """
    x1, y1, x2, y2 = roi_bbox
    roi = frame[y1:y2, x1:x2]
    if roi.size == 0:
        return frame
    mean_luma = float(np.mean(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)))
    if 65.0 <= mean_luma <= 195.0:
        return frame
    target_luma = 128.0
    gamma = float(np.clip(np.log(target_luma / 255.0) / np.log(max(mean_luma, 8.0) / 255.0), 0.65, 1.45))
    lut = np.array([((i / 255.0) ** gamma) * 255.0 for i in range(256)], dtype=np.uint8)
    return cv2.LUT(frame, lut)


def analyze_cnn_and_3d_mask(
    frame: np.ndarray,
    roi_bbox: tuple[int, int, int, int],
    config: AntiSpoofingConfig,
    *,
    landmarks: Any = None,
) -> CnnMaskResult:
    """
    Defense 4 (3D Mask & Silicone Attacks):
    Combines pretrained MiniFASNetV2 ONNX CNN (2.7x padded crop), optional InsightFace liveness ONNX
    (when 5-point landmarks are provided), and subsurface skin / mask seam analysis.
    """
    cnn_frame = _normalize_exposure_for_cnn(frame, roi_bbox)
    mfn_score = _run_minifasnet(cnn_frame, roi_bbox, config)

    if_score: float | None = None
    if landmarks is not None:
        adapter = _get_insightface_liveness_adapter(config.insightface_liveness_path)
        if adapter is not None:
            try:
                pts = np.asarray(landmarks, dtype=np.float32)
                if pts.shape == (5, 2) and np.all(np.isfinite(pts)):
                    res = adapter.predict(cnn_frame, pts)
                    if res.get("status") == "ok" and res.get("live_score") is not None:
                        if_score = float(res["live_score"])
            except Exception:
                if_score = None

    skin_cr_std, seam_ratio = _inspect_mask_seam_and_skin(frame, roi_bbox)

    # Fail-closed if NO pretrained ONNX liveness CNN could run!
    if mfn_score is None and if_score is None:
        return CnnMaskResult(
            passed=False,
            score=0.0,
            minifasnet_score=None,
            insightface_live_score=None,
            skin_cr_std=skin_cr_std,
            seam_ratio=seam_ratio,
            reason="Liveness CNN model unavailable (fail-closed)",
        )

    if mfn_score is not None and if_score is not None:
        cnn_score = 0.40 * mfn_score + 0.60 * if_score
    elif mfn_score is not None:
        cnn_score = mfn_score
    else:
        cnn_score = float(if_score)  # type: ignore[arg-type]

    reasons: list[str] = []
    if cnn_score < config.min_cnn_live_score:
        reasons.append(f"liveness CNN spoof score (cnn={cnn_score:.3f})")
    if skin_cr_std < config.min_skin_cr_std:
        reasons.append(f"flat non-skin chromaticity / silicone surface (cr_std={skin_cr_std:.2f})")
    if seam_ratio > config.max_mask_seam_ratio and cnn_score < 0.85:
        reasons.append(f"sharp mask seam discontinuity around face edges (seam={seam_ratio:.2f})")

    final_score = cnn_score
    if skin_cr_std < config.min_skin_cr_std:
        final_score = min(final_score, 0.35)

    return CnnMaskResult(
        passed=len(reasons) == 0,
        score=float(np.clip(final_score, 0.0, 1.0)),
        minifasnet_score=mfn_score,
        insightface_live_score=if_score,
        skin_cr_std=skin_cr_std,
        seam_ratio=seam_ratio,
        reason="; ".join(reasons) if reasons else "ok",
    )


import asyncio
import concurrent.futures
import os

import cv2
import insightface
import numpy as np
from app.config import settings

_app = None
_executor = concurrent.futures.ThreadPoolExecutor(max_workers=max(os.cpu_count() or 2, 2))


def shutdown_executor() -> None:
    _executor.shutdown(wait=True)


def _preprocess_image(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    max_dim = max(h, w)
    if max_dim > 1280:
        scale = 1280.0 / max_dim
        new_w = int(w * scale)
        new_h = int(h * scale)
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)

    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_eq = clahe.apply(l_chan)
    img = cv2.cvtColor(cv2.merge((l_eq, a_chan, b_chan)), cv2.COLOR_LAB2BGR)

    return img


def _get_model():
    global _app
    if _app is None:
        os.makedirs(settings.insightface_model_dir, exist_ok=True)
        import onnxruntime as ort
        available = ort.get_available_providers()
        valid_providers = [p for p in settings.insightface_providers if p in available]
        if not valid_providers:
            valid_providers = ["CPUExecutionProvider"]
        has_gpu = any(p in valid_providers for p in ("CUDAExecutionProvider", "DmlExecutionProvider"))
        ctx_id = 0 if has_gpu else -1
        _app = insightface.app.FaceAnalysis(
            name="buffalo_l",
            root=settings.insightface_model_dir,
            providers=valid_providers,
        )
        _app.prepare(ctx_id=ctx_id, det_thresh=settings.insightface_det_thresh)
        if has_gpu:
            try:
                dummy = np.zeros((320, 320, 3), dtype=np.uint8)
                _app.get(dummy)
            except Exception:
                pass
    return _app


def _is_high_quality(face) -> bool:
    return face.det_score >= settings.insightface_min_det_score


def _detect_faces_sync(image_bytes: bytes) -> list[dict]:
    img_array = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
    if img is None:
        return []

    img = _preprocess_image(img)

    model = _get_model()
    faces = model.get(img)
    h, w = img.shape[:2]

    results = []
    for face in faces:
        if not _is_high_quality(face):
            continue
        x1, y1, x2, y2 = [int(v) for v in face.bbox]
        results.append(
            {
                "bbox": [x1, y1, x2, y2],
                "det_score": float(face.det_score),
                "pose": [float(v) for v in face.pose],
                "face_width": x2 - x1,
                "face_height": y2 - y1,
                "img_width": w,
                "img_height": h,
            }
        )
    return results


def _extract_embeddings_sync(
    image_bytes: bytes,
    min_det_score: float = 0.0,
) -> list[tuple[bytes, float, dict]]:
    img_array = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
    if img is None:
        return []

    img = _preprocess_image(img)

    model = _get_model()
    faces = model.get(img)
    h, w = img.shape[:2]

    results = []
    for face in faces:
        if face.det_score < min_det_score:
            continue
        emb = face.embedding.astype(np.float32).tobytes()
        x1, y1, x2, y2 = [int(v) for v in face.bbox]
        pose = [float(v) for v in face.pose]
        results.append(
            (
                emb,
                float(face.det_score),
                {
                    "det_score": float(face.det_score),
                    "pose": pose,
                    "bbox": [x1, y1, x2, y2],
                    "face_width": x2 - x1,
                    "face_height": y2 - y1,
                    "img_width": w,
                    "img_height": h,
                },
            )
        )
    return results


async def detect_faces(image_bytes: bytes) -> list[dict]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_executor, _detect_faces_sync, image_bytes)


async def ensure_model_loaded():
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(_executor, _get_model)


async def extract_embeddings(
    image_bytes: bytes,
    min_det_score: float = 0.0,
) -> list[tuple[bytes, float, dict]]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        _executor, _extract_embeddings_sync, image_bytes, min_det_score
    )


def _decode_and_resize_raw(image_bytes: bytes) -> np.ndarray | None:
    """Decode raw color BGR frame capped at 1280px max dimension (preserving colors for anti-spoofing)."""
    img_array = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
    if img is None:
        return None
    h, w = img.shape[:2]
    max_dim = max(h, w)
    if max_dim > 1280:
        scale = 1280.0 / max_dim
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    return img


def _detect_faces_for_gatekeeper_sync(
    image_bytes: bytes,
    min_det_score: float = 0.0,
) -> tuple[np.ndarray | None, np.ndarray | None, list[dict]]:
    """
    Stage 1 only: detect faces (bbox, det_score, kps) and geometric pose/68-pt landmarks
    WITHOUT running ArcFace recognition embedding extraction.
    Returns (raw_bgr_img, preproc_bgr_img, detected_faces).
    """
    raw_img = _decode_and_resize_raw(image_bytes)
    if raw_img is None:
        return None, None, []

    preproc_img = _preprocess_image(raw_img)
    model = _get_model()
    bboxes, kpss = model.det_model.detect(preproc_img, max_num=0, metric="default")
    if bboxes is None or bboxes.shape[0] == 0:
        return raw_img, preproc_img, []

    h, w = preproc_img.shape[:2]
    lm_model = model.models.get("landmark_3d_68")
    detected: list[dict] = []

    for i in range(bboxes.shape[0]):
        raw_bbox = bboxes[i, 0:4]
        det_score = float(bboxes[i, 4])
        if det_score < min_det_score:
            continue
        kps = kpss[i] if kpss is not None else None
        face_obj = insightface.app.common.Face(bbox=raw_bbox, kps=kps, det_score=det_score)
        if lm_model is not None:
            try:
                lm_model.get(preproc_img, face_obj)
            except Exception:
                pass
        x1, y1, x2, y2 = [int(v) for v in raw_bbox]
        pose = [float(v) for v in face_obj.pose] if getattr(face_obj, "pose", None) is not None else [0.0, 0.0, 0.0]
        lm68 = getattr(face_obj, "landmark_3d_68", None)
        detected.append(
            {
                "bbox": [x1, y1, x2, y2],
                "raw_bbox": raw_bbox,
                "kps": kps,
                "det_score": det_score,
                "pose": pose,
                "landmark_3d_68": lm68,
                "face_width": x2 - x1,
                "face_height": y2 - y1,
                "img_width": w,
                "img_height": h,
            }
        )

    return raw_img, preproc_img, detected


def _extract_embeddings_for_verified_sync(
    preproc_img: np.ndarray,
    verified_faces: list[dict],
) -> list[tuple[bytes, float, dict]]:
    """
    Stage 3 (post-liveness): compute 512-d ArcFace embeddings ONLY for faces that passed anti-spoofing.
    Produces identical embeddings to _extract_embeddings_sync.
    """
    if preproc_img is None or not verified_faces:
        return []
    model = _get_model()
    rec_model = model.models.get("recognition")
    if rec_model is None:
        return []

    h, w = preproc_img.shape[:2]
    results: list[tuple[bytes, float, dict]] = []
    for det in verified_faces:
        face_obj = insightface.app.common.Face(
            bbox=det["raw_bbox"],
            kps=det.get("kps"),
            det_score=det["det_score"],
        )
        rec_model.get(preproc_img, face_obj)
        emb = face_obj.embedding.astype(np.float32).tobytes()
        x1, y1, x2, y2 = det["bbox"]
        results.append(
            (
                emb,
                float(det["det_score"]),
                {
                    "det_score": float(det["det_score"]),
                    "pose": det.get("pose", [0.0, 0.0, 0.0]),
                    "bbox": [x1, y1, x2, y2],
                    "face_width": x2 - x1,
                    "face_height": y2 - y1,
                    "img_width": w,
                    "img_height": h,
                },
            )
        )
    return results


async def detect_faces_for_gatekeeper(
    image_bytes: bytes,
    min_det_score: float = 0.0,
) -> tuple[np.ndarray | None, np.ndarray | None, list[dict]]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        _executor, _detect_faces_for_gatekeeper_sync, image_bytes, min_det_score
    )


async def extract_embeddings_for_verified_faces(
    preproc_img: np.ndarray,
    verified_faces: list[dict],
) -> list[tuple[bytes, float, dict]]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        _executor, _extract_embeddings_for_verified_sync, preproc_img, verified_faces
    )

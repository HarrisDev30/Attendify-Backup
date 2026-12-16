from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_DEFAULT_MINIFASNET_PATH = str(_BACKEND_DIR / "models" / "anti_spoofing" / "MiniFASNetV2.onnx")
_DEFAULT_INSIGHTFACE_LIVENESS_PATH = str(_BACKEND_DIR / "models" / "insightface" / "addons" / "liveness.onnx")

SPOOF_REAL = "real"
SPOOF_BLUR_OR_DARK = "blur_or_dark"
SPOOF_OCCLUDED = "occluded"
SPOOF_PRINT_PAPER = "print_paper"
SPOOF_DIGITAL_SCREEN = "digital_screen"
SPOOF_STATIC_REPLAY = "static_replay"
SPOOF_MASK_3D = "mask_3d"
SPOOF_VIRTUAL_CAMERA = "virtual_camera"
SPOOF_TEMPORAL_PENDING = "temporal_pending"
SPOOF_AMBIGUOUS = "ambiguous"

VIRTUAL_CAMERA_KEYWORDS: tuple[str, ...] = (
    "obs virtual",
    "obs-camera",
    "obs camera",
    "manycam",
    "snap camera",
    "snapcam",
    "xsplit",
    "vcam",
    "splitcam",
    "camtwist",
    "e2esoft",
    "youcam",
    "altercam",
    "fake webcam",
    "avatarify",
    "deepfacelive",
    "deepface",
    "mmhmm",
    "chromacam",
    "virtual camera",
    "virtual cam",
    "virtcam",
    "loopback",
)


@dataclass(frozen=True)
class AntiSpoofingConfig:
    """Thresholds and settings for the multi-layered Presentation Attack Detection pipeline."""

    # Quality & Fail-Closed Gates (widened for varied morning/noon/night lighting)
    min_face_width: int = 48
    min_face_height: int = 48
    min_laplacian_var: float = 20.0
    min_brightness: float = 18.0
    max_brightness: float = 244.0
    min_contrast_std: float = 12.0
    max_flat_patch_ratio: float = 0.40

    # Defense 1: Print & Paper Attacks (LBP, 2D FFT, Specular Glare)
    min_lbp_entropy: float = 2.65
    max_halftone_peak_z: float = 5.2
    max_print_glare_ratio: float = 0.22
    glare_sat_max: int = 35
    glare_val_min: int = 235

    # Defense 2: Digital Screen & Video Replay (Moire, Color-Cast, Temporal)
    max_moire_luma_peak_z: float = 5.2
    max_moire_chroma_peak_z: float = 5.6
    max_blue_cast_ratio: float = 1.18
    max_screen_glare_ratio: float = 0.16

    # Defense 3: Static Image & Pre-Recorded Loops (Temporal, Motion, EAR)
    require_temporal_frames: int = 2
    max_history_frames: int = 8
    history_ttl_seconds: float = 4.0
    min_frame_motion_mad: float = 0.25
    min_ear_open: float = 0.12
    loop_repeat_mad_threshold: float = 0.15

    # Defense 4: 3D Mask & Silicone CNN + Padded Seam Inspection
    minifasnet_model_path: str = _DEFAULT_MINIFASNET_PATH
    insightface_liveness_path: str = _DEFAULT_INSIGHTFACE_LIVENESS_PATH
    minifasnet_scale: float = 2.7
    min_cnn_live_score: float = 0.55
    min_skin_cr_std: float = 2.2
    max_mask_seam_ratio: float = 2.6

    # Defense 5: Virtual Camera & Deepfake Boundary / Sensor Noise
    virtual_camera_keywords: tuple[str, ...] = field(default_factory=lambda: VIRTUAL_CAMERA_KEYWORDS)
    max_boundary_blur_mismatch: float = 4.5
    max_noise_residual_mismatch: float = 4.0
    max_client_frame_age_ms: float = 10000.0

    # Overall Fusion Gate
    min_pass_confidence: float = 0.60


DEFAULT_CONFIG = AntiSpoofingConfig()

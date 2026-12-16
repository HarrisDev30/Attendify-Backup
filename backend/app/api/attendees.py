import hashlib
import os
import secrets
import uuid
from datetime import UTC, datetime
from pathlib import Path

from app.config import settings
from app.database import get_session
from app.middleware.auth import (
    DomainScope,
    get_current_user,
    get_domain_scope,
    require_admin,
    require_admin_or_marshal,
)
from app.models.attendee import Attendee, AttendeeType
from app.models.consent import Consent
from app.models.data_removal_request import DataRemovalRequest
from app.models.embedding import Embedding
from app.models.organization import Organization
from app.models.organization_staff import OrganizationStaff
from app.models.user import User, UserRole
from app.utils.security import hash_password
from app.schemas.attendee import (
    AttendeeProfileResponse,
    AttendeeProfileUpdate,
    ConsentRequest,
    ConsentResponse,
    ConsentStatusResponse,
    DataRemovalRequestBody,
    DataRemovalRequestResponse,
)
from app.schemas.registration import (
    AttendeeCreate,
    AttendeeResponse,
    EmbeddingDeleteResult,
    EmbeddingUploadResult,
    RegistrationResetResult,
    RegistrationStatusResponse,
)
from app.services import attendee_service, audit_service, face_recognition, registration_service
from app.services.faiss_index import force_rebuild
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/attendees", tags=["attendees"])


@router.get("/me/profile", response_model=AttendeeProfileResponse)
async def get_my_profile(
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    # Fetch assigned organization leadership roles
    staff_stmt = (
        select(OrganizationStaff, Organization)
        .join(Organization, OrganizationStaff.organization_id == Organization.id)
        .where(OrganizationStaff.user_id == current_user.id)
    )
    staff_res = await session.execute(staff_stmt)
    assigned_orgs_list = []
    for staff_entry, org_entry in staff_res.all():
        org_role_val = staff_entry.org_role.value if hasattr(staff_entry.org_role, "value") else str(staff_entry.org_role)
        assigned_orgs_list.append({
            "organization_id": str(org_entry.id),
            "organization_name": org_entry.name,
            "organization_code": org_entry.code,
            "org_role": org_role_val,
        })

    role_val = current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role)

    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        if current_user.role in (UserRole.admin, UserRole.super_admin, UserRole.org_admin, UserRole.marshal):
            return AttendeeProfileResponse(
                id=str(current_user.id),
                email=current_user.email,
                first_name=current_user.first_name or "Campus",
                last_name=current_user.last_name or "Administrator",
                identifier=current_user.email.split("@")[0],
                attendee_type="staff",
                role=role_val,
                organization_id=None,
                department_id=None,
                department_code="ADMIN",
                department_name="Campus Administration",
                created_at=current_user.created_at or datetime.now(UTC),
                registration_status="exempt",
                num_embeddings=0,
                consent_given=True,
                profile_photo_url=None,
                assigned_organizations=assigned_orgs_list if assigned_orgs_list else None,
            )
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    num_emb = await registration_service.count_embeddings(session, attendee.id)
    org = await session.get(Organization, attendee.organization_id)

    att_type_val = attendee.attendee_type.value if hasattr(attendee.attendee_type, "value") else str(attendee.attendee_type)

    return AttendeeProfileResponse(
        id=str(attendee.id),
        email=current_user.email,
        first_name=attendee.first_name,
        last_name=attendee.last_name,
        identifier=attendee.identifier,
        attendee_type=att_type_val,
        role=role_val,
        organization_id=str(attendee.organization_id),
        department_id=str(attendee.organization_id),
        department_code=org.code if org else None,
        department_name=org.name if org else None,
        created_at=attendee.created_at,
        registration_status="registered" if num_emb > 0 else "not_registered",
        num_embeddings=num_emb,
        consent_given=attendee.consent_given,
        profile_photo_url=attendee.profile_photo_url,
        assigned_organizations=assigned_orgs_list if assigned_orgs_list else None,
    )


@router.put("/me/profile", response_model=AttendeeProfileResponse)
async def update_my_profile(
    body: AttendeeProfileUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    # Students/attendees may only self-update their name; department & ID are admin-managed.
    data: dict[str, str] = {}
    if body.first_name is not None and body.first_name.strip():
        data["first_name"] = body.first_name.strip()
    if body.last_name is not None and body.last_name.strip():
        data["last_name"] = body.last_name.strip()

    if data:
        attendee = await attendee_service.update_attendee(session, attendee.id, data)
        db_user = await session.get(User, current_user.id)
        if db_user is not None:
            if "first_name" in data:
                db_user.first_name = data["first_name"]
            if "last_name" in data:
                db_user.last_name = data["last_name"]
            await session.flush()

    num_emb = await registration_service.count_embeddings(session, attendee.id)
    org = await session.get(Organization, attendee.organization_id)

    att_type_val = attendee.attendee_type.value if hasattr(attendee.attendee_type, "value") else str(attendee.attendee_type)

    return AttendeeProfileResponse(
        id=str(attendee.id),
        email=current_user.email,
        first_name=attendee.first_name,
        last_name=attendee.last_name,
        identifier=attendee.identifier,
        attendee_type=att_type_val,
        organization_id=str(attendee.organization_id),
        department_id=str(attendee.organization_id),
        department_code=org.code if org else None,
        department_name=org.name if org else None,
        created_at=attendee.created_at,
        registration_status="registered" if num_emb > 0 else "not_registered",
        num_embeddings=num_emb,
        consent_given=attendee.consent_given,
        profile_photo_url=attendee.profile_photo_url,
    )


@router.get("/me/consent", response_model=ConsentStatusResponse)
async def get_my_consent(
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")
    return ConsentStatusResponse(
        has_consented=attendee.consent_given,
        consent_date=attendee.consent_given_at,
        consent_version="1.0" if attendee.consent_given else None,
    )


@router.post("/me/consent", response_model=ConsentResponse)
async def update_my_consent(
    body: ConsentRequest,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    updated = await registration_service.update_consent(
        session, attendee.id, body.consent_given
    )
    if updated is None:
        raise HTTPException(status_code=500, detail="Failed to update consent")

    result = await session.execute(
        select(Consent).where(Consent.attendee_id == attendee.id).order_by(Consent.created_at.desc())
    )
    c = result.scalars().first()
    return ConsentResponse(
        success=True,
        consent_id=str(c.id) if c else str(uuid.uuid4()),
        consent_date=updated.consent_given_at or datetime.now(UTC),
    )


@router.post("/me/data-removal", response_model=DataRemovalRequestResponse)
async def request_data_removal(
    body: DataRemovalRequestBody,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    await session.execute(delete(Embedding).where(Embedding.attendee_id == attendee.id))
    attendee.consent_given = False
    attendee.consent_given_at = None

    req = DataRemovalRequest(
        attendee_id=attendee.id,
        reason=body.reason,
        status="completed",
        completed_date=datetime.now(UTC),
    )
    session.add(req)
    await session.commit()
    await session.refresh(req)

    await audit_service.log_action(
        action="BIOMETRIC_DATA_REMOVED",
        resource_type="attendee",
        resource_id=str(attendee.id),
        user_id=current_user.id,
        institution_id=attendee.institution_id,
        details={"request_id": str(req.id), "reason": body.reason},
    )
    background_tasks.add_task(force_rebuild, attendee.institution_id)
    return DataRemovalRequestResponse(success=True, request_id=str(req.id))


@router.post("/me/profile-photo")
async def upload_profile_photo(
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user, create_if_missing=True)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    content = await file.read()
    if len(content) > settings.profile_photo_max_size:
        raise HTTPException(
            status_code=400,
            detail=f"File size exceeds maximum {settings.profile_photo_max_size // (1024*1024)} MB",
        )

    ext = Path(file.filename or "").suffix.lower()
    if not ext or ext not in [".jpg", ".jpeg", ".png", ".webp"]:
        if file.content_type == "image/png":
            ext = ".png"
        elif file.content_type == "image/webp":
            ext = ".webp"
        else:
            ext = ".jpg"

    os.makedirs(settings.profile_photo_dir, exist_ok=True)
    filename = f"{attendee.id}_{uuid.uuid4().hex[:8]}{ext}"
    filepath = Path(settings.profile_photo_dir) / filename
    with open(filepath, "wb") as f:
        f.write(content)

    import base64
    base64_data = base64.b64encode(content).decode("utf-8")
    mime_type = file.content_type or "image/jpeg"
    if "png" in ext:
        mime_type = "image/png"
    elif "webp" in ext:
        mime_type = "image/webp"

    attendee.profile_photo_url = f"data:{mime_type};base64,{base64_data}"
    await session.commit()
    await session.refresh(attendee)
    return {"success": True, "profile_photo_url": attendee.profile_photo_url}


@router.get("/photos/{filename}")
async def get_profile_photo(filename: str):
    clean_name = os.path.basename(filename)
    base_dir = Path(settings.profile_photo_dir).resolve()
    filepath = (base_dir / clean_name).resolve()
    if not filepath.is_relative_to(base_dir) or not filepath.exists() or not filepath.is_file():
        raise HTTPException(status_code=404, detail="Photo not found")
    return FileResponse(filepath)


@router.delete("/me/profile-photo")
async def delete_my_profile_photo(
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    attendee.profile_photo_url = None
    await session.commit()
    return {"success": True}


@router.get("/me/registration/status", response_model=RegistrationStatusResponse)
async def get_my_registration_status(
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    num_emb = await registration_service.count_embeddings(session, attendee.id)
    embeddings = await registration_service.get_embeddings(session, attendee.id)
    last_reg = embeddings[0].created_at.isoformat() if embeddings else None

    return RegistrationStatusResponse(
        is_registered=num_emb >= 6,
        num_embeddings=num_emb,
        can_register=num_emb < 6,
        last_registration=last_reg,
    )


@router.post("/me/embeddings", response_model=EmbeddingUploadResult)
async def upload_my_embedding(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    image_angle: str | None = Form(None),
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    image_bytes = await file.read()
    if len(image_bytes) > settings.max_image_size_bytes:
        raise HTTPException(
            status_code=400,
            detail=f"Image too large — maximum {settings.max_image_size_bytes // (1024*1024)} MB",
        )
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Empty file")

    face_data = await face_recognition.extract_embeddings(
        image_bytes, min_det_score=settings.insightface_min_det_score
    )
    if not face_data:
        raise HTTPException(
            status_code=400,
            detail="No face detected in the uploaded image",
        )

    # Sort faces by area descending so the primary user face is first
    face_data.sort(
        key=lambda item: item[2].get("face_width", 0) * item[2].get("face_height", 0),
        reverse=True,
    )

    primary_info = face_data[0][2]
    primary_area = max(primary_info.get("face_width", 0) * primary_info.get("face_height", 0), 1)
    img_area = max(primary_info.get("img_width", 1) * primary_info.get("img_height", 1), 1)

    # Only flag multiple faces if there is a genuine second foreground person competing in frame
    conflicting_faces = []
    for item in face_data[1:]:
        det_score = item[1]
        info = item[2]
        area = info.get("face_width", 0) * info.get("face_height", 0)
        if (
            det_score >= 0.65
            and (area / img_area) >= 0.10
            and (area / primary_area) >= 0.55
        ):
            conflicting_faces.append(item)

    if conflicting_faces:
        raise HTTPException(
            status_code=400,
            detail="Multiple faces detected — ensure only one face is in frame",
        )

    embedding_bytes, det_score, _ = face_data[0]

    # Enforce guided enrollment photo quality (reject dark, shadowed, or blurry frames)
    import cv2
    import numpy as np
    from app.anti_spoofing.config import AntiSpoofingConfig
    from app.anti_spoofing.quality import assess_face_quality

    enroll_cfg = AntiSpoofingConfig(
        min_brightness=38.0,
        min_laplacian_var=24.0,
        min_contrast_std=16.0,
    )
    raw_img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    q_res = assess_face_quality(raw_img, primary_info.get("bbox"), enroll_cfg)
    if not q_res.passed:
        raise HTTPException(
            status_code=400,
            detail=f"Photo quality check failed ({q_res.reason}). Please ensure even, bright lighting and hold steady.",
        )

    rx1, ry1, rx2, ry2 = q_res.roi_bbox
    face_gray = cv2.cvtColor(raw_img[ry1:ry2, rx1:rx2], cv2.COLOR_BGR2GRAY)
    mid_x = max(1, face_gray.shape[1] // 2)
    left_mean = float(face_gray[:, :mid_x].mean())
    right_mean = float(face_gray[:, mid_x:].mean())
    if min(left_mean, right_mean) < 28.0 or abs(left_mean - right_mean) > 50.0:
        raise HTTPException(
            status_code=400,
            detail="Lighting is too uneven (one side of your face is in shadow). Please face a brighter light source.",
        )

    emb = await registration_service.save_embedding(
        session=session,
        attendee_id=attendee.id,
        embedding_bytes=embedding_bytes,
        camera_angle=image_angle,
    )

    background_tasks.add_task(force_rebuild)
    num_emb = await registration_service.count_embeddings(session, attendee.id)

    return EmbeddingUploadResult(
        success=True,
        embedding_id=str(emb.id),
        num_embeddings=num_emb,
        message=f"Face embedding saved for {image_angle or 'frontal'}",
    )


@router.delete("/me/embeddings/{embedding_id}", response_model=EmbeddingDeleteResult)
async def delete_my_embedding(
    embedding_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    ok = await registration_service.delete_embedding(session, attendee.id, embedding_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Embedding not found")

    background_tasks.add_task(force_rebuild)
    num_emb = await registration_service.count_embeddings(session, attendee.id)
    return EmbeddingDeleteResult(success=True, remaining_embeddings=num_emb)


@router.post("/me/registration/reset", response_model=RegistrationResetResult)
async def reset_my_registration(
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    attendee = await _get_attendee_for_user(session, current_user)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee profile not found")

    await registration_service.reset_registration(session, attendee.id)
    background_tasks.add_task(force_rebuild)
    return RegistrationResetResult(success=True, status="reset_complete")


@router.get("/{attendee_id}/profile-photo")
async def get_attendee_profile_photo(
    attendee_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    attendee = await session.get(Attendee, attendee_id)
    if attendee and attendee.profile_photo_url and attendee.profile_photo_url.startswith("data:image/"):
        import base64
        try:
            header, b64data = attendee.profile_photo_url.split(",", 1)
            media_type = header.split(";")[0].replace("data:", "")
            image_bytes = base64.b64decode(b64data)
            from fastapi import Response
            return Response(content=image_bytes, media_type=media_type)
        except Exception:
            pass

    dir_path = Path(settings.profile_photo_dir)
    matches = list(dir_path.glob(f"{attendee_id}*"))
    if not matches and attendee and attendee.user_id:
        matches = list(dir_path.glob(f"{attendee.user_id}*"))

    if not matches:
        raise HTTPException(status_code=404, detail="Photo file not found")

    photo_path = matches[0]
    return FileResponse(photo_path)


@router.get("", response_model=list[AttendeeResponse])
async def list_attendees(
    session: AsyncSession = Depends(get_session),
    scope: DomainScope = Depends(get_domain_scope),
):
    query = (
        select(Attendee, Organization)
        .outerjoin(Organization, Attendee.organization_id == Organization.id)
        .order_by(Attendee.last_name, Attendee.first_name)
    )
    query = scope.scope_query(query, Attendee)

    result = await session.execute(query)
    rows = result.all()
    res = []
    dir_path = Path(settings.profile_photo_dir)
    has_photo_cache: set[str] | None = None
    for a, org in rows:
        att_type_val = a.attendee_type.value if hasattr(a.attendee_type, "value") else str(a.attendee_type)
        photo_url = a.profile_photo_url
        if not photo_url:
            if has_photo_cache is None:
                has_photo_cache = {p.name.split("_")[0] for p in dir_path.glob("*")} if dir_path.exists() else set()
            if str(a.id) in has_photo_cache or (a.user_id and str(a.user_id) in has_photo_cache):
                photo_url = f"/api/attendees/{a.id}/profile-photo"
        res.append(
            AttendeeResponse(
                id=str(a.id),
                identifier=a.identifier,
                first_name=a.first_name,
                last_name=a.last_name,
                email=a.email,
                attendee_type=att_type_val,
                department_id=str(a.organization_id) if a.organization_id else "",
                department_name=org.name if org else None,
                department_code=org.code if org else None,
                consent_given=a.consent_given,
                consent_given_at=a.consent_given_at,
                profile_photo_url=photo_url,
                created_at=a.created_at,
            )
        )
    return res


@router.post("", response_model=AttendeeResponse, status_code=status.HTTP_201_CREATED)
async def create_attendee(
    body: AttendeeCreate,
    session: AsyncSession = Depends(get_session),
    scope: DomainScope = Depends(get_domain_scope),
):
    if not scope.is_admin_or_higher:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin authorization required")

    dept_id = uuid.UUID(body.department_id)
    scope.assert_can_manage_org(dept_id)

    current_user = scope.user
    existing = await session.execute(
        select(Attendee).where(
            Attendee.identifier == body.identifier,
            Attendee.institution_id == current_user.institution_id,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Attendee with identifier '{body.identifier}' already exists in this campus",
        )
    if body.email:
        existing_email = await session.execute(
            select(Attendee).where(
                Attendee.email == body.email,
                Attendee.institution_id == current_user.institution_id,
            )
        )
        if existing_email.scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Attendee with email '{body.email}' already exists in this campus",
            )
    org = await session.get(Organization, dept_id)
    if org is None or (current_user.role != UserRole.super_admin and org.institution_id != current_user.institution_id):
        raise HTTPException(status_code=404, detail="Department not found for this campus")

    data = body.model_dump()
    data["organization_id"] = dept_id
    data["institution_id"] = current_user.institution_id
    if "department_id" in data:
        del data["department_id"]
    data["attendee_type"] = AttendeeType(body.attendee_type)

    # Auto-provision or link User account for authenticated campus access
    target_user_id = None
    newly_provisioned_user: User | None = None
    if body.email:
        user_res = await session.execute(select(User).where(User.email == body.email))
        existing_user = user_res.scalar_one_or_none()
        if existing_user:
            target_user_id = existing_user.id
        else:
            target_role = UserRole.staff if body.attendee_type in ("faculty", "staff") else UserRole.student
            new_user = User(
                email=body.email,
                password_hash=hash_password(secrets.token_urlsafe(32)),
                first_name=body.first_name,
                last_name=body.last_name,
                role=target_role,
                institution_id=current_user.institution_id,
            )
            session.add(new_user)
            await session.flush()
            target_user_id = new_user.id
            newly_provisioned_user = new_user

    if target_user_id:
        data["user_id"] = target_user_id

    attendee = await attendee_service.create_attendee(session, data)

    if newly_provisioned_user is not None:
        from app.services.auth_service import create_access_token
        from app.services.email_service import send_password_reset_email

        pwd_fp = hashlib.sha256(newly_provisioned_user.password_hash.encode("utf-8")).hexdigest()[:16]
        setup_token = create_access_token(
            {
                "purpose": "password_reset",
                "sub": str(newly_provisioned_user.id),
                "pwd_fp": pwd_fp,
            },
            expires_minutes=60 * 24,
        )
        setup_link = f"{settings.frontend_base_url.rstrip('/')}/reset-password?token={setup_token}"
        try:
            await send_password_reset_email(newly_provisioned_user.email, setup_link)
        except Exception:
            pass
    att_type_val = attendee.attendee_type.value if hasattr(attendee.attendee_type, "value") else str(attendee.attendee_type)
    return AttendeeResponse(
        id=str(attendee.id),
        identifier=attendee.identifier,
        first_name=attendee.first_name,
        last_name=attendee.last_name,
        email=attendee.email,
        attendee_type=att_type_val,
        department_id=str(attendee.organization_id) if attendee.organization_id else "",
        department_name=org.name if org else None,
        department_code=org.code if org else None,
        consent_given=attendee.consent_given,
        consent_given_at=attendee.consent_given_at,
        profile_photo_url=attendee.profile_photo_url,
        created_at=attendee.created_at,
    )


@router.get("/{attendee_id}", response_model=AttendeeResponse)
async def get_attendee(
    attendee_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    scope: DomainScope = Depends(get_domain_scope),
):
    attendee = await attendee_service.get_attendee(session, attendee_id)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee not found")
    if not scope.is_super_admin:
        if scope.institution_id and attendee.institution_id != scope.institution_id:
            raise HTTPException(status_code=404, detail="Attendee not found")
        if (scope.is_org_admin or scope.is_marshal) and attendee.organization_id not in scope.assigned_org_ids:
            raise HTTPException(status_code=404, detail="Attendee not found")

    org = await session.get(Organization, attendee.organization_id)
    att_type_val = attendee.attendee_type.value if hasattr(attendee.attendee_type, "value") else str(attendee.attendee_type)
    photo_url = attendee.profile_photo_url
    if not photo_url:
        disk_matches = list(Path(settings.profile_photo_dir).glob(f"{attendee.id}*"))
        if disk_matches:
            photo_url = f"/api/attendees/{attendee.id}/profile-photo"
    return AttendeeResponse(
        id=str(attendee.id),
        identifier=attendee.identifier,
        first_name=attendee.first_name,
        last_name=attendee.last_name,
        email=attendee.email,
        attendee_type=att_type_val,
        department_id=str(attendee.organization_id) if attendee.organization_id else "",
        department_name=org.name if org else None,
        department_code=org.code if org else None,
        consent_given=attendee.consent_given,
        consent_given_at=attendee.consent_given_at,
        profile_photo_url=photo_url,
        created_at=attendee.created_at,
    )


@router.put("/{attendee_id}", response_model=AttendeeResponse)
async def update_attendee(
    attendee_id: uuid.UUID,
    body: AttendeeCreate,
    session: AsyncSession = Depends(get_session),
    scope: DomainScope = Depends(get_domain_scope),
):
    if not scope.is_admin_or_higher:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin authorization required")

    attendee_check = await attendee_service.get_attendee(session, attendee_id)
    if attendee_check is None:
        raise HTTPException(status_code=404, detail="Attendee not found")
    if not scope.is_super_admin:
        if attendee_check.institution_id != scope.institution_id:
            raise HTTPException(status_code=404, detail="Attendee not found")
        if scope.is_org_admin:
            scope.assert_can_manage_org(attendee_check.organization_id)

    data = body.model_dump()
    if "department_id" in data and data["department_id"]:
        new_dept_id = uuid.UUID(data.pop("department_id"))
        if not scope.is_super_admin and scope.is_org_admin:
            scope.assert_can_manage_org(new_dept_id)
        data["organization_id"] = new_dept_id
    data["attendee_type"] = AttendeeType(body.attendee_type)
    attendee = await attendee_service.update_attendee(session, attendee_id, data)
    if attendee is None:
        raise HTTPException(status_code=404, detail="Attendee not found")
    org = await session.get(Organization, attendee.organization_id)
    att_type_val = attendee.attendee_type.value if hasattr(attendee.attendee_type, "value") else str(attendee.attendee_type)
    return AttendeeResponse(
        id=str(attendee.id),
        identifier=attendee.identifier,
        first_name=attendee.first_name,
        last_name=attendee.last_name,
        email=attendee.email,
        attendee_type=att_type_val,
        department_id=str(attendee.organization_id) if attendee.organization_id else "",
        department_name=org.name if org else None,
        department_code=org.code if org else None,
        consent_given=attendee.consent_given,
        consent_given_at=attendee.consent_given_at,
        profile_photo_url=attendee.profile_photo_url,
        created_at=attendee.created_at,
    )


@router.delete("/{attendee_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_attendee(
    attendee_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    scope: DomainScope = Depends(get_domain_scope),
):
    if not scope.is_admin_or_higher:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin authorization required")

    attendee_check = await attendee_service.get_attendee(session, attendee_id)
    if attendee_check is None:
        raise HTTPException(status_code=404, detail="Attendee not found")
    if not scope.is_super_admin:
        if attendee_check.institution_id != scope.institution_id:
            raise HTTPException(status_code=404, detail="Attendee not found")
        if scope.is_org_admin:
            scope.assert_can_manage_org(attendee_check.organization_id)

    ok = await attendee_service.delete_attendee(session, attendee_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Attendee not found")
    return None


from app.models.organization_staff import OrganizationStaff
from app.models.user import UserRole


async def _get_attendee_for_user(
    session: AsyncSession,
    user: User,
    create_if_missing: bool = False,
) -> Attendee | None:
    result = await session.execute(
        select(Attendee).where(Attendee.user_id == user.id)
    )
    att = result.scalar_one_or_none()
    if att is None and user.email:
        res2 = await session.execute(
            select(Attendee).where(func.lower(Attendee.email) == user.email.lower())
        )
        att = res2.scalar_one_or_none()
        if att and att.user_id is None:
            att.user_id = user.id
            await session.commit()
            await session.refresh(att)

    if att is None and create_if_missing:
        att_type = AttendeeType.student if user.role == UserRole.student else AttendeeType.staff
        inst_id = user.institution_id
        org_id = None
        if inst_id:
            org_res = await session.execute(
                select(Organization.id).where(Organization.institution_id == inst_id).limit(1)
            )
            org_id = org_res.scalar_one_or_none()

        att = Attendee(
            user_id=user.id,
            first_name=user.first_name or "User",
            last_name=user.last_name or "",
            email=user.email,
            identifier=user.email.split("@")[0].upper() if user.email else f"U-{str(user.id)[:8]}",
            attendee_type=att_type,
            institution_id=inst_id,
            organization_id=org_id,
            consent_given=True,
        )
        session.add(att)
        await session.commit()
        await session.refresh(att)

    return att

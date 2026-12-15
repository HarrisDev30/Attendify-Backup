import asyncio
import hashlib
import secrets
import uuid

from app.config import settings
from app.database import get_session
from app.middleware.auth import get_current_user, require_admin
from app.models.attendee import Attendee, AttendeeType
from app.models.institution import Institution
from app.models.organization import Organization
from app.models.organization_staff import OrganizationStaff, OrgRole
from app.models.user import User, UserRole
from app.schemas.auth import (
    GoogleAuthRequest,
    GoogleAuthResponse,
    GoogleCompleteProfileRequest,
    LoginRequest,
    PasswordResetConfirmSchema,
    PasswordResetRequestSchema,
    RegisterRequest,
    RegisterStaffRequest,
    RegisterStudentRequest,
    TokenResponse,
    UserProfileResponse,
    UserResponse,
)
from app.services.auth_service import create_access_token, decode_token
from app.services.email_service import send_password_reset_email
from app.utils.security import hash_password, verify_password
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

router = APIRouter(prefix="/api/auth", tags=["auth"])


async def _get_assigned_org_ids(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    res = await session.execute(
        select(OrganizationStaff.organization_id).where(OrganizationStaff.user_id == user_id)
    )
    org_ids = [str(org_id) for org_id in res.scalars().all()]
    if not org_ids:
        att_res = await session.execute(
            select(Attendee.organization_id).where(Attendee.user_id == user_id)
        )
        att_org_id = att_res.scalar_one_or_none()
        if att_org_id:
            org_ids.append(str(att_org_id))
    return org_ids


async def _get_marshal_org_ids(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    res = await session.execute(
        select(OrganizationStaff.organization_id).where(
            OrganizationStaff.user_id == user_id,
            OrganizationStaff.org_role.in_([OrgRole.MARSHAL, OrgRole.ADMIN]),
        )
    )
    return [str(org_id) for org_id in res.scalars().all()]


async def _build_user_profile(
    session: AsyncSession,
    user: User,
    institution: Institution | None = None,
    attendee: Attendee | None = None,
) -> UserProfileResponse:
    assigned_orgs = await _get_assigned_org_ids(session, user.id)
    marshal_orgs = await _get_marshal_org_ids(session, user.id)
    is_marshal_role = user.role in (UserRole.marshal, UserRole.admin, UserRole.super_admin, UserRole.org_admin)
    is_marshal = is_marshal_role or len(marshal_orgs) > 0
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)

    inst_id = str(user.institution_id) if user.institution_id else (str(institution.id) if institution else None)
    inst_name = institution.name if institution else None
    inst_code = institution.code if institution else None

    photo_url = attendee.profile_photo_url if attendee else None
    if not photo_url:
        from pathlib import Path
        from app.config import settings
        dir_path = Path(settings.profile_photo_dir)
        check_id = attendee.id if attendee else user.id
        matches = list(dir_path.glob(f"{check_id}*"))
        if matches:
            photo_url = f"/api/attendees/{check_id}/profile-photo"

    return UserProfileResponse(
        id=str(user.id),
        email=user.email,
        first_name=user.first_name or (attendee.first_name if attendee else None),
        last_name=user.last_name or (attendee.last_name if attendee else None),
        role=role_val,
        institution_id=inst_id,
        institution_name=inst_name,
        institution_code=inst_code,
        attendee_id=str(attendee.id) if attendee else None,
        attendee_type=attendee.attendee_type.value if attendee and hasattr(attendee.attendee_type, "value") else str(attendee.attendee_type) if attendee else None,
        profile_photo_url=photo_url,
        assigned_org_ids=assigned_orgs,
        is_marshal=is_marshal,
        marshal_org_ids=marshal_orgs,
    )


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, session: AsyncSession = Depends(get_session)):
    result = await session.execute(
        select(User, Institution, Attendee)
        .outerjoin(Institution, User.institution_id == Institution.id)
        .outerjoin(Attendee, User.id == Attendee.user_id)
        .where(User.email == body.email)
    )
    row = result.first()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email, password, or institution portal.",
        )

    user, institution, attendee = row
    if attendee is None:
        from app.api.attendees import _get_attendee_for_user
        attendee = await _get_attendee_for_user(session, user)

    if not verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email, password, or institution portal.",
        )

    # Tenant portal scope validation for non-super admins
    if body.institution_slug and user.role != UserRole.super_admin:
        clean_slug = body.institution_slug.strip().lower()
        inst_res = await session.execute(
            select(Institution).where(func.lower(Institution.code) == clean_slug)
        )
        target_inst = inst_res.scalar_one_or_none()

        user_inst_id = user.institution_id
        if not user_inst_id:
            att_res = await session.execute(
                select(Attendee).options(selectinload(Attendee.organization)).where(Attendee.user_id == user.id)
            )
            att = att_res.scalar_one_or_none()
            if att and att.organization and att.organization.institution_id:
                user_inst_id = att.organization.institution_id

        if not target_inst or (user_inst_id and user_inst_id != target_inst.id):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="This account does not belong to this campus portal. Please log in through your institution portal.",
            )

    user_profile = await _build_user_profile(session, user, institution, attendee)
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)

    token = create_access_token(
        {
            "sub": str(user.id),
            "email": user.email,
            "role": role_val,
            "institution_id": str(user.institution_id) if user.institution_id else None,
            "institution_code": institution.code if institution else None,
            "attendee_id": str(attendee.id) if attendee else None,
            "assigned_org_ids": user_profile.assigned_org_ids,
            "is_marshal": user_profile.is_marshal,
            "marshal_org_ids": user_profile.marshal_org_ids,
        }
    )
    return TokenResponse(
        access_token=token,
        user=user_profile,
    )


@router.post("/register/student", status_code=status.HTTP_201_CREATED)
async def register_student(
    body: RegisterStudentRequest,
    session: AsyncSession = Depends(get_session),
):
    return await _register_attendee(
        session, body, UserRole.student, AttendeeType.student, "Student ID"
    )


@router.post("/register/staff", status_code=status.HTTP_201_CREATED)
async def register_staff(
    body: RegisterStaffRequest,
    session: AsyncSession = Depends(get_session),
):
    return await _register_attendee(
        session, body, UserRole.staff, AttendeeType.staff, "Employee ID"
    )


async def _register_attendee(
    session: AsyncSession,
    body: RegisterStudentRequest | RegisterStaffRequest,
    role: UserRole,
    attendee_type: AttendeeType,
    identifier_label: str,
) -> dict:
    if body.password != body.password_confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Passwords do not match",
        )

    existing = await session.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    dept_id = uuid.UUID(body.department_id)
    org = await session.get(Organization, dept_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Department or organization not found")

    institution_id = org.institution_id

    if body.identifier:
        existing_id = await session.execute(
            select(Attendee).where(
                Attendee.identifier == body.identifier,
                Attendee.institution_id == institution_id,
            )
        )
        if existing_id.scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{identifier_label} already registered in this institution",
            )

    user = User(
        email=body.email,
        password_hash=hash_password(body.password),
        first_name=body.first_name,
        last_name=body.last_name,
        role=role,
        institution_id=institution_id,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    attendee = Attendee(
        institution_id=institution_id,
        user_id=user.id,
        identifier=body.identifier or str(user.id),
        first_name=body.first_name,
        last_name=body.last_name,
        email=body.email,
        attendee_type=attendee_type,
        organization_id=dept_id,
    )
    session.add(attendee)
    await session.flush()

    institution = await session.get(Institution, institution_id)
    user_profile = await _build_user_profile(session, user, institution, attendee)
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)

    token = create_access_token(
        {
            "sub": str(user.id),
            "email": user.email,
            "role": role_val,
            "institution_id": str(institution_id),
            "institution_code": institution.code if institution else None,
            "attendee_id": str(attendee.id),
            "assigned_org_ids": user_profile.assigned_org_ids,
            "is_marshal": user_profile.is_marshal,
            "marshal_org_ids": user_profile.marshal_org_ids,
        }
    )

    return TokenResponse(
        access_token=token,
        user=user_profile,
    )


@router.post("/register", response_model=UserResponse)
async def register(
    body: RegisterRequest,
    session: AsyncSession = Depends(get_session),
    current_admin: User = Depends(require_admin),
):
    result = await session.execute(select(User).where(User.email == body.email))
    if result.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    # Super admin can assign any institution or none; regular admin assigns their own institution
    target_institution_id = current_admin.institution_id
    if current_admin.role == UserRole.super_admin and body.institution_id:
        target_institution_id = uuid.UUID(body.institution_id)

    user = User(
        email=body.email,
        password_hash=hash_password(body.password),
        first_name=body.first_name,
        last_name=body.last_name,
        role=UserRole(body.role),
        institution_id=target_institution_id,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )
    return UserResponse(
        id=str(user.id),
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        role=user.role.value if hasattr(user.role, "value") else str(user.role),
        institution_id=str(user.institution_id) if user.institution_id else None,
    )


@router.get("/me", response_model=UserProfileResponse)
async def me(
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    from app.api.attendees import _get_attendee_for_user
    attendee = await _get_attendee_for_user(session, current_user)

    institution = None
    if current_user.institution_id:
        institution = await session.get(Institution, current_user.institution_id)

    return await _build_user_profile(session, current_user, institution, attendee)


def _parse_allowed_domains(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [d.strip().lstrip("@").lower() for d in raw.split(",") if d.strip()]


def _email_matches_domains(email: str, allowed_domains: str | None) -> bool:
    domains = _parse_allowed_domains(allowed_domains)
    if not domains:
        return True
    email_domain = email.rsplit("@", 1)[-1].lower() if "@" in email else ""
    return email_domain in domains


def _verify_google_token_sync(id_token_str: str, client_id: str) -> dict:
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token as google_id_token

    return google_id_token.verify_oauth2_token(
        id_token_str,
        google_requests.Request(),
        client_id,
    )


async def _issue_token_response(
    session: AsyncSession,
    user: User,
    institution: Institution | None,
    attendee: Attendee | None,
) -> TokenResponse:
    user_profile = await _build_user_profile(session, user, institution, attendee)
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    token = create_access_token(
        {
            "sub": str(user.id),
            "email": user.email,
            "role": role_val,
            "institution_id": str(user.institution_id) if user.institution_id else None,
            "institution_code": institution.code if institution else None,
            "attendee_id": str(attendee.id) if attendee else None,
            "assigned_org_ids": user_profile.assigned_org_ids,
            "is_marshal": user_profile.is_marshal,
            "marshal_org_ids": user_profile.marshal_org_ids,
        }
    )
    return TokenResponse(access_token=token, user=user_profile)


@router.post("/google", response_model=GoogleAuthResponse)
async def google_auth(body: GoogleAuthRequest, session: AsyncSession = Depends(get_session)):
    if not settings.google_client_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Sign-In is not configured on the server.",
        )

    try:
        id_info = await asyncio.to_thread(
            _verify_google_token_sync, body.id_token, settings.google_client_id
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Google credential.",
        )

    if not id_info.get("email_verified"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google account email is not verified.",
        )

    email = str(id_info.get("email", "")).strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="Google token did not include an email.")

    first_name = str(id_info.get("given_name") or "").strip() or None
    last_name = str(id_info.get("family_name") or "").strip() or None

    # 1. Existing user -> log in
    result = await session.execute(
        select(User, Institution, Attendee)
        .outerjoin(Institution, User.institution_id == Institution.id)
        .outerjoin(Attendee, User.id == Attendee.user_id)
        .where(func.lower(User.email) == email)
    )
    row = result.first()
    if row:
        user, institution, attendee = row
        if attendee is None:
            from app.api.attendees import _get_attendee_for_user
            attendee = await _get_attendee_for_user(session, user)

        if body.institution_slug and user.role != UserRole.super_admin:
            clean_slug = body.institution_slug.strip().lower()
            inst_res = await session.execute(
                select(Institution).where(func.lower(Institution.code) == clean_slug)
            )
            target_inst = inst_res.scalar_one_or_none()
            if not target_inst or (user.institution_id and user.institution_id != target_inst.id):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="This account does not belong to this campus portal.",
                )

        token_resp = await _issue_token_response(session, user, institution, attendee)
        return GoogleAuthResponse(
            status="authenticated",
            access_token=token_resp.access_token,
            user=token_resp.user,
        )

    # 2. New user -> check institution domain rules & return onboarding token
    matched_inst: Institution | None = None
    if body.institution_slug:
        clean_slug = body.institution_slug.strip().lower()
        inst_res = await session.execute(
            select(Institution).where(func.lower(Institution.code) == clean_slug, Institution.is_active.is_(True))
        )
        portal_inst = inst_res.scalar_one_or_none()
        if portal_inst:
            if not _email_matches_domains(email, getattr(portal_inst, "allowed_domains", None)):
                allowed = ", ".join(f"@{d}" for d in _parse_allowed_domains(portal_inst.allowed_domains))
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"{portal_inst.name} requires an institutional Google email ({allowed}).",
                )
            matched_inst = portal_inst
    else:
        inst_rows = (
            await session.execute(select(Institution).where(Institution.is_active.is_(True)))
        ).scalars().all()
        email_domain = email.rsplit("@", 1)[-1].lower()
        for inst in inst_rows:
            if email_domain in _parse_allowed_domains(getattr(inst, "allowed_domains", None)):
                matched_inst = inst
                break

    onboarding_token = create_access_token(
        {
            "purpose": "google_onboarding",
            "email": email,
            "first_name": first_name,
            "last_name": last_name,
        },
        expires_minutes=15,
    )
    return GoogleAuthResponse(
        status="needs_onboarding",
        onboarding_token=onboarding_token,
        email=email,
        first_name=first_name,
        last_name=last_name,
        matched_institution_id=str(matched_inst.id) if matched_inst else None,
        matched_institution_name=matched_inst.name if matched_inst else None,
        matched_institution_code=matched_inst.code if matched_inst else None,
    )


@router.post("/google/complete-profile", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def google_complete_profile(
    body: GoogleCompleteProfileRequest,
    session: AsyncSession = Depends(get_session),
):
    payload = decode_token(body.onboarding_token)
    if not payload or payload.get("purpose") != "google_onboarding":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Onboarding session expired. Please sign in with Google again.",
        )

    email = str(payload.get("email", "")).strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="Invalid onboarding token.")

    existing = await session.execute(select(User).where(func.lower(User.email) == email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered.")

    try:
        dept_id = uuid.UUID(body.department_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid organization/department ID.")

    org = await session.get(Organization, dept_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Department or organization not found.")

    institution = await session.get(Institution, org.institution_id)
    if institution is None or not institution.is_active:
        raise HTTPException(status_code=404, detail="Institution not found or inactive.")

    if not _email_matches_domains(email, getattr(institution, "allowed_domains", None)):
        allowed = ", ".join(f"@{d}" for d in _parse_allowed_domains(institution.allowed_domains))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{institution.name} requires an institutional Google email ({allowed}).",
        )

    clean_identifier = body.identifier.strip()
    existing_id = await session.execute(
        select(Attendee).where(
            Attendee.identifier == clean_identifier,
            Attendee.institution_id == institution.id,
        )
    )
    if existing_id.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Student ID already registered in this institution.",
        )

    user = User(
        email=email,
        password_hash=hash_password(secrets.token_urlsafe(32)),
        first_name=body.first_name.strip(),
        last_name=body.last_name.strip(),
        role=UserRole.student,
        institution_id=institution.id,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered.")

    attendee = Attendee(
        institution_id=institution.id,
        user_id=user.id,
        identifier=clean_identifier,
        first_name=body.first_name.strip(),
        last_name=body.last_name.strip(),
        email=email,
        attendee_type=AttendeeType.student,
        organization_id=dept_id,
    )
    session.add(attendee)
    await session.flush()

    return await _issue_token_response(session, user, institution, attendee)


def _password_fingerprint(password_hash: str) -> str:
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]


@router.post("/request-password-reset")
async def request_password_reset(
    body: PasswordResetRequestSchema,
    session: AsyncSession = Depends(get_session),
):
    clean_email = body.email.strip().lower()
    res = await session.execute(select(User).where(func.lower(User.email) == clean_email))
    user = res.scalar_one_or_none()

    if user is not None:
        reset_token = create_access_token(
            {
                "purpose": "password_reset",
                "sub": str(user.id),
                "pwd_fp": _password_fingerprint(user.password_hash),
            },
            expires_minutes=15,
        )
        base_url = settings.frontend_base_url.rstrip("/")
        reset_link = f"{base_url}/reset-password?token={reset_token}"
        await send_password_reset_email(user.email, reset_link)

    return {
        "message": "If an account with that email exists, a password reset link has been sent."
    }


@router.post("/reset-password")
async def reset_password(
    body: PasswordResetConfirmSchema,
    session: AsyncSession = Depends(get_session),
):
    if body.new_password != body.confirm_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Passwords do not match.",
        )

    payload = decode_token(body.token)
    if not payload or payload.get("purpose") != "password_reset":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired password reset link.",
        )

    try:
        user_id = uuid.UUID(str(payload.get("sub")))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid reset token.")

    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")

    if payload.get("pwd_fp") != _password_fingerprint(user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This password reset link has already been used or invalidated.",
        )

    user.password_hash = hash_password(body.new_password)
    await session.flush()
    return {"message": "Password has been reset successfully. You can now sign in."}

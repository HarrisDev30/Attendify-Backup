import client from "./client";
import type {
  AdminRegisterRequest,
  AdminUserResponse,
  GoogleAuthResponse,
  GoogleCompleteProfileRequest,
  LoginRequest,
  RegisterAttendeeRequest,
  TokenResponse,
  UserProfileResponse,
} from "../types/auth";

export async function login(body: LoginRequest): Promise<TokenResponse> {
  const { data } = await client.post<TokenResponse>("/auth/login", body);
  return data;
}

export async function registerStudent(
  body: RegisterAttendeeRequest,
): Promise<TokenResponse> {
  const { data } = await client.post<TokenResponse>("/auth/register/student", body);
  return data;
}

export async function registerStaff(
  body: RegisterAttendeeRequest,
): Promise<TokenResponse> {
  const { data } = await client.post<TokenResponse>("/auth/register/staff", body);
  return data;
}

export async function register(
  body: AdminRegisterRequest,
): Promise<AdminUserResponse> {
  const { data } = await client.post<AdminUserResponse>("/auth/register", body);
  return data;
}

export async function getMe(): Promise<UserProfileResponse> {
  const { data } = await client.get<UserProfileResponse>("/auth/me");
  return data;
}

export async function googleAuth(
  idToken: string,
  institutionSlug?: string,
): Promise<GoogleAuthResponse> {
  const { data } = await client.post<GoogleAuthResponse>("/auth/google", {
    id_token: idToken,
    institution_slug: institutionSlug,
  });
  return data;
}

export async function completeGoogleProfile(
  body: GoogleCompleteProfileRequest,
): Promise<TokenResponse> {
  const { data } = await client.post<TokenResponse>("/auth/google/complete-profile", body);
  return data;
}

export async function requestPasswordReset(email: string): Promise<{ message: string }> {
  const { data } = await client.post<{ message: string }>("/auth/request-password-reset", {
    email,
  });
  return data;
}

export async function confirmPasswordReset(body: {
  token: string;
  new_password: string;
  confirm_password: string;
}): Promise<{ message: string }> {
  const { data } = await client.post<{ message: string }>("/auth/reset-password", body);
  return data;
}

export interface SecurityAuditLogEntry {
  id: string;
  action: string;
  resource_type: string;
  resource_id: string | null;
  user_id: string | null;
  actor_email: string | null;
  ip_address: string | null;
  details: Record<string, unknown> | null;
  timestamp: string | null;
}

export async function setUserActiveStatus(
  userId: string,
  isActive: boolean
): Promise<{ message: string; user_id: string; is_active: boolean }> {
  const { data } = await client.patch<{
    message: string;
    user_id: string;
    is_active: boolean;
  }>(`/auth/users/${userId}/active`, { is_active: isActive });
  return data;
}

export async function getSecurityAuditLogs(params?: {
  action?: string;
  limit?: number;
}): Promise<SecurityAuditLogEntry[]> {
  const { data } = await client.get<SecurityAuditLogEntry[]>("/auth/audit-logs", {
    params,
  });
  return data;
}

import { useEffect, useState } from "react";
import { Navigate, Link, useLocation, useNavigate } from "react-router-dom";
import {
  Alert,
  Badge,
  Button,
  Group,
  Select,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { IconAlertCircle, IconArrowLeft, IconArrowRight, IconCheck, IconId, IconScan, IconSchool } from "@tabler/icons-react";
import { completeGoogleProfile } from "../../api/auth";
import { getDepartments } from "../../api/departments";
import { getInstitutions } from "../../api/institutions";
import { useAuthStore } from "../../store/authStore";
import type { DepartmentResponse, GoogleAuthResponse } from "../../types/auth";
import type { InstitutionPublicResponse } from "../../types/institution";
import { getApiError } from "../../utils/error";
import { roleHome } from "../../utils/routes";
import "./AuthPages.css";

export default function CompleteProfilePage() {
  const location = useLocation();
  const navigate = useNavigate();
  const setSession = useAuthStore((s) => s.setSession);
  const onboarding = location.state as GoogleAuthResponse | null;

  const [firstName, setFirstName] = useState(onboarding?.first_name || "");
  const [lastName, setLastName] = useState(onboarding?.last_name || "");
  const [identifier, setIdentifier] = useState("");
  const [institutionId, setInstitutionId] = useState<string | null>(
    onboarding?.matched_institution_id || null,
  );
  const [departmentId, setDepartmentId] = useState<string | null>(null);

  const [institutions, setInstitutions] = useState<InstitutionPublicResponse[]>([]);
  const [departments, setDepartments] = useState<DepartmentResponse[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getInstitutions(true)
      .then(setInstitutions)
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!institutionId) {
      setDepartments([]);
      setDepartmentId(null);
      return;
    }
    getDepartments({ institution_id: institutionId, org_type: "college" })
      .then((res) => {
        setDepartments(res.items || []);
        setDepartmentId(null);
      })
      .catch(() => setDepartments([]));
  }, [institutionId]);

  if (!onboarding?.onboarding_token || !onboarding?.email) {
    return <Navigate to="/login" replace />;
  }

  const lockedInstitution = Boolean(onboarding.matched_institution_id);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!departmentId) {
      setError("Please select your college or organization.");
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      const res = await completeGoogleProfile({
        onboarding_token: onboarding.onboarding_token!,
        first_name: firstName.trim(),
        last_name: lastName.trim(),
        identifier: identifier.trim(),
        department_id: departmentId,
      });
      if (res.access_token && res.user) {
        setSession(res.access_token, res.user);
        navigate(roleHome(res.user.role), { replace: true });
      }
    } catch (err: unknown) {
      setError(getApiError(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-page-container" data-theme="light">
      <header className="auth-top-nav">
        <div className="auth-nav-inner">
          <Link to="/" className="landing-brand">
            <div className="brand-logo-mark">
              <IconScan size={20} color="#ffffff" stroke={2.5} />
            </div>
            <span className="brand-title">Attendify</span>
            <span className="brand-version-badge">v2.0</span>
          </Link>

          <Link to="/login" className="auth-nav-back-btn">
            <IconArrowLeft size={15} />
            <span>Back to Login</span>
          </Link>
        </div>
      </header>

      <main className="auth-main-content">
        <div className="auth-glass-card">
          <Stack gap="xs" mb="lg">
            <Group justify="space-between" align="center">
              <Title order={2} className="auth-title">
                Complete Your Profile
              </Title>
              <Badge color="teal" variant="light" leftSection={<IconCheck size={12} />}>
                Google Verified
              </Badge>
            </Group>
            <Text size="sm" c="dimmed">
              Signed in as <strong>{onboarding.email}</strong>. Finish setting up your student profile to continue.
            </Text>
          </Stack>

          <form onSubmit={handleSubmit}>
            <Stack gap="md">
              <Group grow>
                <TextInput
                  label="First Name"
                  value={firstName}
                  onChange={(e) => setFirstName(e.currentTarget.value)}
                  required
                />
                <TextInput
                  label="Last Name"
                  value={lastName}
                  onChange={(e) => setLastName(e.currentTarget.value)}
                  required
                />
              </Group>

              <Select
                label="Institution / Campus"
                placeholder="Select your school"
                leftSection={<IconSchool size={16} />}
                data={institutions.map((i) => ({ value: i.id, label: i.name }))}
                value={institutionId}
                onChange={setInstitutionId}
                disabled={lockedInstitution}
                description={
                  lockedInstitution
                    ? `Matched automatically from your @${onboarding.email.split("@")[1]} email`
                    : undefined
                }
                required
                searchable
              />

              <Select
                label="College / Organization"
                placeholder={institutionId ? "Select your college or organization" : "Select an institution first"}
                data={departments.map((d) => ({
                  value: d.id,
                  label: `${d.code} — ${d.name}`,
                }))}
                value={departmentId}
                onChange={setDepartmentId}
                disabled={!institutionId}
                required
                searchable
              />

              <TextInput
                label="Student ID"
                placeholder="e.g. 2026-00123"
                leftSection={<IconId size={16} />}
                value={identifier}
                onChange={(e) => setIdentifier(e.currentTarget.value)}
                required
              />

              {error && (
                <Alert icon={<IconAlertCircle size={16} />} color="red" radius="md">
                  {error}
                </Alert>
              )}

              <Button
                type="submit"
                fullWidth
                loading={submitting}
                className="auth-btn-submit"
                rightSection={<IconArrowRight size={16} />}
              >
                Complete Registration
              </Button>
            </Stack>
          </form>
        </div>
      </main>
    </div>
  );
}

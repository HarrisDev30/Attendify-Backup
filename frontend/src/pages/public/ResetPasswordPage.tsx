import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Alert, Button, Stack, Text, TextInput, Title } from "@mantine/core";
import { IconAlertCircle, IconArrowLeft, IconCheck, IconLock, IconScan } from "@tabler/icons-react";
import { confirmPasswordReset } from "../../api/auth";
import { getApiError } from "../../utils/error";
import "./AuthPages.css";

export default function ResetPasswordPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const token = searchParams.get("token") || "";

  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) {
      setError("Missing reset token. Please request a new password reset link.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      const res = await confirmPasswordReset({
        token,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      setSuccess(res.message);
      window.setTimeout(() => navigate("/login", { replace: true }), 1800);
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
          <Stack ta="center" mb="lg" gap={4}>
            <Title order={2} style={{ letterSpacing: "-0.5px", color: "var(--auth-text-heading)" }}>
              Set a New Password
            </Title>
            <Text size="sm" c="dimmed">
              Enter your new password below (at least 8 characters).
            </Text>
          </Stack>

          <form onSubmit={handleSubmit}>
            <Stack gap="md">
              <TextInput
                type="password"
                label="New Password"
                placeholder="••••••••"
                leftSection={<IconLock size={16} />}
                value={newPassword}
                onChange={(e) => setNewPassword(e.currentTarget.value)}
                minLength={8}
                required
              />
              <TextInput
                type="password"
                label="Confirm New Password"
                placeholder="••••••••"
                leftSection={<IconLock size={16} />}
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.currentTarget.value)}
                minLength={8}
                required
              />

              {error && (
                <Alert icon={<IconAlertCircle size={16} />} color="red" radius="md">
                  {error}
                </Alert>
              )}
              {success && (
                <Alert icon={<IconCheck size={16} />} color="teal" radius="md">
                  {success}
                </Alert>
              )}

              <Button
                type="submit"
                fullWidth
                loading={submitting}
                disabled={Boolean(success)}
                className="auth-btn-submit"
              >
                Update Password
              </Button>
            </Stack>
          </form>
        </div>
      </main>
    </div>
  );
}

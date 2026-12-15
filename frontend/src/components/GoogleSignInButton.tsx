import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert, Box, Divider, Text } from "@mantine/core";
import { IconAlertCircle } from "@tabler/icons-react";
import { googleAuth } from "../api/auth";
import { useAuthStore } from "../store/authStore";
import { roleHome } from "../utils/routes";
import { getApiError } from "../utils/error";

declare global {
  interface Window {
    google?: {
      accounts?: {
        id?: {
          initialize: (config: {
            client_id: string;
            callback: (response: { credential?: string }) => void;
          }) => void;
          renderButton: (
            parent: HTMLElement,
            options: {
              theme?: "outline" | "filled_blue" | "filled_black";
              size?: "large" | "medium" | "small";
              width?: number;
              text?: "signin_with" | "signup_with" | "continue_with";
              shape?: "rectangular" | "pill";
            },
          ) => void;
        };
      };
    };
  }
}

interface GoogleSignInButtonProps {
  institutionSlug?: string;
  mode?: "signin" | "signup";
}

export function GoogleSignInButton({
  institutionSlug,
  mode = "signin",
}: GoogleSignInButtonProps) {
  const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID as string | undefined;
  const buttonRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const navigate = useNavigate();
  const setSession = useAuthStore((s) => s.setSession);

  useEffect(() => {
    if (!clientId || !buttonRef.current) return;

    let cancelled = false;
    const initGsi = () => {
      if (cancelled || !buttonRef.current) return false;
      const gsi = window.google?.accounts?.id;
      if (!gsi) return false;

      gsi.initialize({
        client_id: clientId,
        callback: async ({ credential }) => {
          if (!credential) return;
          setError(null);
          setLoading(true);
          try {
            const res = await googleAuth(credential, institutionSlug);
            if (res.status === "authenticated" && res.access_token && res.user) {
              setSession(res.access_token, res.user);
              navigate(roleHome(res.user.role), { replace: true });
            } else if (res.status === "needs_onboarding" && res.onboarding_token) {
              navigate("/complete-profile", { state: res, replace: true });
            }
          } catch (err: unknown) {
            setError(getApiError(err));
          } finally {
            setLoading(false);
          }
        },
      });

      buttonRef.current.innerHTML = "";
      gsi.renderButton(buttonRef.current, {
        theme: "outline",
        size: "large",
        width: 340,
        text: mode === "signup" ? "signup_with" : "continue_with",
        shape: "rectangular",
      });
      return true;
    };

    if (!initGsi()) {
      const interval = window.setInterval(() => {
        if (initGsi()) window.clearInterval(interval);
      }, 250);
      return () => {
        cancelled = true;
        window.clearInterval(interval);
      };
    }

    return () => {
      cancelled = true;
    };
  }, [clientId, institutionSlug, mode, navigate, setSession]);

  if (!clientId) {
    return null;
  }

  return (
    <Box mt="md">
      <Divider
        label={
          <Text size="xs" c="dimmed">
            OR
          </Text>
        }
        labelPosition="center"
        mb="md"
      />
      {error && (
        <Alert icon={<IconAlertCircle size={16} />} color="red" radius="md" mb="sm">
          {error}
        </Alert>
      )}
      <Box
        ref={buttonRef}
        style={{
          display: "flex",
          justifyContent: "center",
          opacity: loading ? 0.6 : 1,
          pointerEvents: loading ? "none" : "auto",
        }}
      />
    </Box>
  );
}

import { useEffect, useState, useCallback } from "react";
import { useLocation } from "react-router-dom";
import { ActionIcon, Group, Paper, Text, ThemeIcon } from "@mantine/core";
import { IconAlertTriangle, IconInfoCircle, IconX } from "@tabler/icons-react";
import { getSystemStatus } from "../../api/superAdmin";
import type { SystemStatus } from "../../api/superAdmin";
import { getTenantSlugFromHostname } from "../../utils/tenant";
import { useAuthStore } from "../../store/authStore";

const TONE_STYLES: Record<string, { bg: string; border: string; accent: string; text: string }> = {
  blue: { bg: "#eff6ff", border: "#bfdbfe", accent: "#2563eb", text: "#1e3a8a" },
  teal: { bg: "#f0fdfa", border: "#99f6e4", accent: "#0d9488", text: "#134e4a" },
  orange: { bg: "#fff7ed", border: "#fed7aa", accent: "#ea580c", text: "#7c2d12" },
  amber: { bg: "#fffbeb", border: "#fde68a", accent: "#d97706", text: "#78350f" },
  red: { bg: "#fef2f2", border: "#fecaca", accent: "#dc2626", text: "#7f1d1d" },
};

export default function MaintenanceBanner() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [dismissedKey, setDismissedKey] = useState<string | null>(() =>
    sessionStorage.getItem("dismissed_broadcast_key"),
  );
  const location = useLocation();
  const { user } = useAuthStore();

  const fetchStatus = useCallback(() => {
    getSystemStatus()
      .then(setStatus)
      .catch(() => {});
  }, []);

  useEffect(() => {
    fetchStatus();
    const interval = setInterval(fetchStatus, 10000);
    window.addEventListener("system_status_updated", fetchStatus);
    return () => {
      clearInterval(interval);
      window.removeEventListener("system_status_updated", fetchStatus);
    };
  }, [fetchStatus]);

  if (!status || (!status.maintenance_mode && !status.announcement)) {
    return null;
  }

  // Filter by target campus if scoped
  const target = (status.target_campus || "all").toLowerCase().trim();
  if (target !== "all") {
    const hostTenant = (getTenantSlugFromHostname() || "").toLowerCase();
    const pathParts = location.pathname.split("/").filter(Boolean);
    const firstSegment = pathParts[0]?.toLowerCase() || "";
    const userTenant = (user?.institution_code || "").toLowerCase();

    const isMatchingCampus =
      hostTenant === target || firstSegment === target || userTenant === target;

    if (!isMatchingCampus) {
      return null;
    }
  }

  const broadcastKey = `${status.updated_at || ""}:${status.announcement || ""}:${status.maintenance_mode}`;
  if (!status.maintenance_mode && dismissedKey === broadcastKey) {
    return null;
  }

  const toneKey = (status.banner_type || (status.maintenance_mode ? "orange" : "blue")).toLowerCase();
  const tone = TONE_STYLES[toneKey] || TONE_STYLES.blue;

  const handleDismiss = () => {
    sessionStorage.setItem("dismissed_broadcast_key", broadcastKey);
    setDismissedKey(broadcastKey);
  };

  return (
    <div
      style={{
        position: "fixed",
        bottom: 20,
        right: 20,
        zIndex: 1000,
        maxWidth: "min(440px, calc(100vw - 32px))",
      }}
    >
      <Paper
        shadow="md"
        radius="md"
        p="sm"
        style={{
          backgroundColor: tone.bg,
          border: `1px solid ${tone.border}`,
          borderLeft: `4px solid ${tone.accent}`,
          color: tone.text,
        }}
      >
        <Group align="flex-start" justify="space-between" gap="sm" wrap="nowrap">
          <Group align="flex-start" gap="xs" wrap="nowrap">
            <ThemeIcon
              variant="transparent"
              size="sm"
              style={{ color: tone.accent, marginTop: 2, flexShrink: 0 }}
            >
              {status.maintenance_mode ? <IconAlertTriangle size={18} /> : <IconInfoCircle size={18} />}
            </ThemeIcon>
            <Text size="sm" fw={600} style={{ color: tone.text, lineHeight: 1.4 }}>
              {status.maintenance_mode && "[System Maintenance] "}
              {status.announcement || "Scheduled system maintenance is currently in progress."}
            </Text>
          </Group>

          {!status.maintenance_mode && (
            <ActionIcon
              variant="subtle"
              size="sm"
              aria-label="Dismiss announcement"
              onClick={handleDismiss}
              style={{ color: tone.text, flexShrink: 0 }}
            >
              <IconX size={15} />
            </ActionIcon>
          )}
        </Group>
      </Paper>
    </div>
  );
}

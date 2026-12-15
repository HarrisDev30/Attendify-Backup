import { create } from "zustand";
import type { UserProfileResponse } from "../types/auth";
import * as authApi from "../api/auth";
import { setSessionExpiredHandler } from "../utils/session";
import { getApiError } from "../utils/error";

interface AuthState {
  token: string | null;
  user: UserProfileResponse | null;
  loading: boolean;
  error: string | null;
  login: (email: string, password: string, institutionSlug?: string) => Promise<void>;
  setSession: (token: string, user: UserProfileResponse) => void;
  logout: () => void;
  restoreSession: () => Promise<void>;
  clearError: () => void;
  setProfilePhotoUrl: (url: string | null) => void;
}

export const useAuthStore = create<AuthState>((set, get) => ({
  token: localStorage.getItem("token"),
  user: null,
  loading: !!localStorage.getItem("token"),
  error: null,

  login: async (email, password, institutionSlug) => {
    set({ loading: true, error: null });
    try {
      const res = await authApi.login({ email, password, institution_slug: institutionSlug });
      localStorage.setItem("token", res.access_token);
      const user = res.user || await authApi.getMe();
      set({ token: res.access_token, user, loading: false });
    } catch (err: unknown) {
      const msg = getApiError(err);
      set({ error: msg, loading: false });
      throw err;
    }
  },

  setSession: (token, user) => {
    localStorage.setItem("token", token);
    set({ token, user, loading: false, error: null });
  },

  logout: () => {
    localStorage.removeItem("token");
    set({ token: null, user: null, error: null });
  },

  restoreSession: async () => {
    const token = get().token;
    if (!token) return;
    set({ loading: true });
    try {
      const user = await authApi.getMe();
      set({ user, loading: false });
    } catch {
      localStorage.removeItem("token");
      set({ token: null, user: null, loading: false });
    }
  },

  clearError: () => set({ error: null }),

  setProfilePhotoUrl: (url) =>
    set((state) => ({
      user: state.user ? { ...state.user, profile_photo_url: url } : null,
    })),
}));

setSessionExpiredHandler(() => useAuthStore.getState().logout());

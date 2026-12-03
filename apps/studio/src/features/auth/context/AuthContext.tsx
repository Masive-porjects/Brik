"use client";

import React, { createContext, useContext, useEffect, useState, useCallback, useRef } from "react";
import type { User, AuthChangeEvent, Session } from "@supabase/supabase-js";
import { createClient } from "@/lib/supabase/client";
import { audioEngine } from "@/adapters/audio/engine";
import { purgeUserScopedState } from "@/lib/purgeUserState";
import { setKnownUserId } from "@/adapters/api/knownUser";
import type { AuthContextType, UserProfile } from "../types";
import SignOutModal from "../components/SignOutModal";

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const supabase = createClient();

  const lastSessionRef = useRef<string | null>(null);
  // `undefined` means no auth event has been observed yet; the first event only
  // records the identity so a normal page load never purges persisted state.
  const authUserIdRef = useRef<string | null | undefined>(undefined);

  const fetchProfile = useCallback(async (userId: string, currentUser?: User) => {
    // Guard: don't re-fetch if session hasn't changed
    if (lastSessionRef.current === userId) return;
    lastSessionRef.current = userId;

    try {
      const { data, error } = await supabase
        .from("profiles")
        .select("*")
        .eq("id", userId)
        .single();

      if (!error && data) {
        const resolvedEmail =
          data.email ||
          currentUser?.email ||
          (currentUser?.user_metadata?.email as string | undefined) ||
          (currentUser?.identities?.find((id) => id.identity_data?.email)?.identity_data?.email as string | undefined) ||
          null;

        setProfile({
          id: data.id,
          email: resolvedEmail,
          display_name: data.display_name,
          avatar_url: data.avatar_url,
          role: (data.role?.toLowerCase() as UserProfile["role"]) || "user",
          created_at: data.created_at,
          updated_at: data.updated_at,
        });

        // Self-heal: If profile in db had email null but we have resolvedEmail, update it!
        if (!data.email && resolvedEmail) {
          supabase
            .from("profiles")
            .update({ email: resolvedEmail })
            .eq("id", userId)
            .then(() => {});
        }
      } else {
        // Fallback to user metadata & self-heal by writing to public.profiles
        const fallbackDisplayName =
          currentUser?.user_metadata?.full_name ||
          currentUser?.user_metadata?.name ||
          currentUser?.email?.split("@")[0] ||
          "Producer";
        const fallbackAvatar =
          currentUser?.user_metadata?.avatar_url ||
          currentUser?.user_metadata?.picture ||
          null;
        const fallbackRole =
          (currentUser?.app_metadata?.role as UserProfile["role"]) ||
          (currentUser?.user_metadata?.role as UserProfile["role"]) ||
          "user";

        const resolvedEmail =
          currentUser?.email ||
          (currentUser?.user_metadata?.email as string | undefined) ||
          (currentUser?.identities?.find((id) => id.identity_data?.email)?.identity_data?.email as string | undefined) ||
          null;

        const newProfileData: UserProfile = {
          id: userId,
          email: resolvedEmail,
          display_name: fallbackDisplayName,
          avatar_url: fallbackAvatar,
          role: fallbackRole,
        };

        setProfile(newProfileData);

        // Auto-provision in database only if profile doesn't exist yet (never overwrite role)
        supabase
          .from("profiles")
          .insert({
            id: userId,
            email: resolvedEmail,
            display_name: fallbackDisplayName,
            avatar_url: fallbackAvatar,
            role: fallbackRole,
          })
          .then((res: { error?: { message?: string } | null }) => {
            if (res?.error) {
              console.warn("Auto-provision profile:", res.error.message);
            }
          });
      }
    } catch {
      // Graceful fallback
      if (currentUser) {
        const resolvedEmail =
          currentUser.email ||
          (currentUser.user_metadata?.email as string | undefined) ||
          (currentUser.identities?.find((id) => id.identity_data?.email)?.identity_data?.email as string | undefined) ||
          null;

        setProfile({
          id: userId,
          email: resolvedEmail,
          display_name: currentUser.email?.split("@")[0] || "Producer",
          avatar_url: null,
          role: "user",
        });
      }
    }
  }, [supabase]);

  const refreshProfile = useCallback(async () => {
    if (user?.id) {
      await fetchProfile(user.id, user);
    }
  }, [user, fetchProfile]);

  useEffect(() => {
    let isMounted = true;

    async function initAuth() {
      try {
        const {
          data: { session },
        } = await supabase.auth.getSession();

        if (isMounted) {
          const activeUser = session?.user ?? null;
          setKnownUserId(activeUser?.id ?? null);
          setUser(activeUser);
          if (activeUser) {
            await fetchProfile(activeUser.id, activeUser);
          } else {
            setProfile(null);
          }
        }
      } catch (err) {
        console.error("Auth init error:", err);
      } finally {
        if (isMounted) {
          setIsLoading(false);
        }
      }
    }

    initAuth();

    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange(
      async (_event: AuthChangeEvent, session: Session | null) => {
        const activeUser = session?.user ?? null;
        const activeUserId = activeUser?.id ?? null;
        if (
          authUserIdRef.current !== undefined &&
          authUserIdRef.current !== activeUserId
        ) {
          void purgeUserScopedState({
            disposeAudio: () => audioEngine.disposeEngine(),
          });
        }
        authUserIdRef.current = activeUserId;
        setKnownUserId(activeUserId);
      setUser(activeUser);
      if (activeUser) {
        await fetchProfile(activeUser.id, activeUser);
      } else {
        setProfile(null);
      }
      setIsLoading(false);
    });

    return () => {
      isMounted = false;
      subscription.unsubscribe();
    };
  }, [supabase, fetchProfile]);

  const [isSigningOut, setIsSigningOut] = useState(false);

  const signOut = useCallback(async () => {
    setIsSigningOut(true);
    try {
      await supabase.auth.signOut();
    } catch (err) {
      console.error("Error signing out:", err);
    }
    try {
      await purgeUserScopedState({
        disposeAudio: () => audioEngine.disposeEngine(),
      });
    } catch (err) {
      console.error("Error purging user state:", err);
    } finally {
      if (typeof window !== "undefined") {
        // Clear all user-scoped state before redirect
        setProfile(null);
        setUser(null);
        setKnownUserId(null);
        setTimeout(() => {
          window.location.href = "/";
        }, 900);
      }
    }
  }, [supabase]);

  const rawRole =
    profile?.role ||
    (user?.app_metadata?.role as string) ||
    (user?.user_metadata?.role as string) ||
    "user";
  const role: UserProfile["role"] =
    typeof rawRole === "string" && rawRole.trim().toLowerCase() === "admin"
      ? "admin"
      : "user";
  const isAdmin = role === "admin";

  const activeDisplayName =
    profile?.display_name ||
    user?.user_metadata?.full_name ||
    user?.user_metadata?.name ||
    user?.email?.split("@")[0] ||
    "Producer";

  // Keep the last meaningful display name so the sign-out modal can still greet the
  // user by name after the session is cleared (which would fall back to "Producer").
  //
  // Adjusting state during render is React's sanctioned "derive from props" pattern,
  // but ONLY with a guard that compares against the current state. The previous
  // version guarded on `activeDisplayName !== "Producer"` instead, so it re-armed
  // the setState on every render of any real user. React only tolerated that while
  // its eager-bailout optimisation held, and that optimisation requires
  // `fiber.lanes === NoLanes` — it switches off as soon as any update is pending
  // (HMR, StrictMode's double render, an unsettled setUser), and then the tree
  // spins until React throws "Too many re-renders".
  //
  // Comparing against `lastDisplayName` is what makes it terminate: it only sets
  // when the value genuinely differs, so the second pass finds nothing to do.
  // The `!== "Producer"` clause is kept so a cleared session cannot erase the
  // name we wanted to greet the user with.
  //
  // A `useEffect` is not an option here: `react-hooks/set-state-in-effect` is an
  // error in this codebase, which is presumably why this ended up unguarded.
  const [lastDisplayName, setLastDisplayName] = useState(activeDisplayName);
  if (activeDisplayName !== lastDisplayName && activeDisplayName !== "Producer") {
    setLastDisplayName(activeDisplayName);
  }

  return (
    <AuthContext.Provider
      value={{
        user,
        profile,
        role,
        isAdmin,
        isLoading,
        isSigningOut,
        signOut,
        refreshProfile,
      }}
    >
      {children}
      <SignOutModal
        isOpen={isSigningOut}
        displayName={lastDisplayName}
      />
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextType {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}

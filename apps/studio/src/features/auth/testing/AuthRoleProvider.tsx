import type { ReactNode } from "react";

import { AuthContext } from "../context/authContextValue";
import { roleAccess } from "../services/profileAccess";
import type { AuthContextType, UserRole } from "../types";

/** Test-only provider: renders its children as a signed-in user with `role`. */
export function AuthRoleProvider({ role, children }: { role: UserRole; children: ReactNode }) {
  const value: AuthContextType = {
    user: null,
    profile: null,
    role,
    ...roleAccess(role),
    isLoading: false,
    isSigningOut: false,
    signOut: async () => {},
    refreshProfile: async () => {},
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** `wrapper` for `render`/`renderHook` that renders as `role`. */
export function withRole(role: UserRole) {
  return function RoleWrapper({ children }: { children: ReactNode }) {
    return <AuthRoleProvider role={role}>{children}</AuthRoleProvider>;
  };
}

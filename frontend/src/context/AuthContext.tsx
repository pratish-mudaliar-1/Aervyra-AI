/**
 * frontend/src/context/AuthContext.tsx
 * ------------------------------------
 * Role-Based Access Control (RBAC) and user session management.
 * Role Hierarchy: viewer (1) < operator (2) < engineer (3) < admin (4).
 */

import React, { createContext, useContext, useEffect, useState } from "react";
import { Role, UserProfile } from "../api/types";
import { api } from "../api/client";

const ROLE_RANK: Record<Role, number> = {
  viewer: 1,
  operator: 2,
  engineer: 3,
  admin: 4,
};

interface AuthContextType {
  user: UserProfile | null;
  isLoading: boolean;
  login: (u: string, p: string) => Promise<void>;
  logout: () => Promise<void>;
  hasRole: (minRole: Role) => boolean;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  async function refreshUser() {
    try {
      // First ensure CSRF token is available
      await api.fetchCsrf();
      const profile = await api.getMe();
      setUser(profile);
    } catch {
      setUser(null);
    } finally {
      setIsLoading(false);
    }
  }

  useEffect(() => {
    refreshUser();
    api.onUnauthorized(() => {
      setUser(null);
    });
  }, []);

  async function login(u: string, p: string) {
    const profile = await api.login(u, p);
    setUser(profile);
  }

  async function logout() {
    try {
      await api.logout();
    } finally {
      setUser(null);
    }
  }

  function hasRole(minRole: Role): boolean {
    if (!user) return false;
    const userRank = ROLE_RANK[user.role] || 0;
    const requiredRank = ROLE_RANK[minRole] || 99;
    return userRank >= requiredRank;
  }

  return (
    <AuthContext.Provider value={{ user, isLoading, login, logout, hasRole, refreshUser }}>
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within an AuthProvider");
  return ctx;
}

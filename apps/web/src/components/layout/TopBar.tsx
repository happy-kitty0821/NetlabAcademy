"use client";

import { Bell, LogOut, User } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import type { User as UserType } from "@/types/api";

interface TopBarProps {
  user:      UserType | null;
  onLogout?: () => void;
  title?:    string;
}

export function TopBar({ user, onLogout, title }: TopBarProps) {
  return (
    <header className="h-14 flex items-center justify-between px-6 bg-white border-b border-line sticky top-0 z-10">
      <div className="flex items-center gap-3">
        {title && <h1 className="text-sm font-semibold text-fg">{title}</h1>}
      </div>

      <div className="flex items-center gap-2">
        <button
          className="p-2 rounded-md text-fg-muted hover:text-fg hover:bg-overlay transition-colors"
          aria-label="Notifications"
        >
          <Bell size={15} />
        </button>

        {user && (
          <div className="flex items-center gap-2 pl-2 border-l border-line">
            <div
              className="w-7 h-7 rounded-full flex items-center justify-center bg-accent-subtle text-accent"
              aria-hidden="true"
            >
              <User size={13} />
            </div>
            <div className="hidden sm:flex flex-col">
              <span className="text-xs font-medium text-fg leading-tight">
                {user.full_name || user.email}
              </span>
              <Badge variant={user.role as "admin" | "instructor" | "student"} className="mt-0.5">
                {user.role}
              </Badge>
            </div>
            {onLogout && (
              <Button variant="ghost" size="sm" onClick={onLogout} aria-label="Log out" className="ml-1">
                <LogOut size={13} />
                <span className="hidden sm:inline">Log out</span>
              </Button>
            )}
          </div>
        )}
      </div>
    </header>
  );
}

"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import {
  Activity, BookOpen, FileQuestion, FlaskConical, GraduationCap, LayoutDashboard,
  Mail, Network, Settings, SlidersHorizontal, Users, ChevronLeft, ChevronRight,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { useAuth } from "@/lib/auth-context";
import type { Role } from "@/types/api";

interface NavItem {
  label: string;
  href: string;
  icon: React.ElementType;
  /** Roles that see this link; omitted = everyone signed in. */
  roles?: Role[];
}

const NAV: NavItem[] = [
  { label: "Dashboard", href: "/dashboard",     icon: LayoutDashboard },
  { label: "Courses",   href: "/courses",        icon: BookOpen },
  { label: "Question bank", href: "/questions",  icon: FileQuestion, roles: ["instructor", "admin"] },
  { label: "Labs",      href: "/labs",           icon: FlaskConical },
  { label: "Workspace", href: "/labs/workspace", icon: Network },
];

const BOTTOM_NAV: NavItem[] = [
  { label: "Devices",  href: "/admin/devices", icon: Network, roles: ["admin"] },
  { label: "All courses", href: "/admin/courses", icon: GraduationCap, roles: ["admin"] },
  { label: "Users",    href: "/admin/users",   icon: Users,   roles: ["admin"] },
  { label: "Live labs", href: "/admin/simulations", icon: Activity, roles: ["admin"] },
  { label: "Email",    href: "/admin/email",   icon: Mail,    roles: ["admin"] },
  { label: "Platform", href: "/admin/settings", icon: SlidersHorizontal, roles: ["admin"] },
  { label: "Settings", href: "/settings",      icon: Settings },
];

export function Sidebar() {
  const pathname    = usePathname();
  const [collapsed, setCollapsed] = useState(false);
  const { user } = useAuth();

  // Phones and narrow windows: start with the icons only, so the page keeps
  // the width.  The button still expands it.
  useEffect(() => {
    const narrow = window.matchMedia("(max-width: 767px)");
    if (narrow.matches) setCollapsed(true);
    const onChange = (e: MediaQueryListEvent) => { if (e.matches) setCollapsed(true); };
    narrow.addEventListener("change", onChange);
    return () => narrow.removeEventListener("change", onChange);
  }, []);
  // UI convenience only: the API enforces roles server-side.
  const visible = (item: NavItem) =>
    !item.roles || (user !== null && item.roles.includes(user.role));

  return (
    <aside
      className={cn(
        "flex flex-col shrink-0 h-screen sticky top-0 bg-white border-r border-line transition-all duration-200",
        collapsed ? "w-12" : "w-56"
      )}
    >
      {/* Logo / collapse button */}
      <div className="h-14 flex items-center justify-between px-3 border-b border-line overflow-hidden">
        {!collapsed && (
          <span className="flex items-center gap-2 font-semibold text-fg text-sm truncate">
            <Network size={16} className="text-accent shrink-0" />
            NetLab<span className="text-accent">Academy</span>
          </span>
        )}
        {collapsed && <Network size={16} className="text-accent mx-auto" />}
        <button
          onClick={() => setCollapsed((v) => !v)}
          className={cn(
            "p-1.5 rounded-md text-fg-muted hover:text-fg hover:bg-overlay transition-colors shrink-0",
            collapsed && "mx-auto"
          )}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          title={collapsed ? "Expand" : "Collapse"}
        >
          {collapsed ? <ChevronRight size={14} /> : <ChevronLeft size={14} />}
        </button>
      </div>

      {/* Primary nav */}
      <nav aria-label="Main navigation" className="flex-1 overflow-y-auto py-3 px-2">
        <ul role="list" className="space-y-0.5">
          {NAV.filter(visible).map((item) => (
            <li key={item.href}>
              <NavLink item={item} pathname={pathname} collapsed={collapsed} />
            </li>
          ))}
        </ul>
      </nav>

      {/* Bottom nav */}
      <div className="border-t border-line py-3 px-2">
        <ul role="list" className="space-y-0.5">
          {BOTTOM_NAV.filter(visible).map((item) => (
            <li key={item.href}>
              <NavLink item={item} pathname={pathname} collapsed={collapsed} />
            </li>
          ))}
        </ul>
      </div>
    </aside>
  );
}

function NavLink({
  item, pathname, collapsed,
}: {
  item:      NavItem;
  pathname:  string;
  collapsed: boolean;
}) {
  const active = item.href === "/labs"
    ? pathname === "/labs"
    : pathname === item.href || pathname.startsWith(item.href + "/");
  const Icon = item.icon;

  return (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      title={collapsed ? item.label : undefined}
      className={cn(
        "flex items-center gap-3 px-2 py-2 text-sm rounded-md transition-colors duration-100",
        collapsed ? "justify-center" : "",
        active
          ? "bg-accent-subtle text-accent font-medium"
          : "text-fg-muted hover:text-fg hover:bg-overlay"
      )}
    >
      <Icon size={15} aria-hidden="true" className="shrink-0" />
      {!collapsed && item.label}
    </Link>
  );
}

import { useEffect, useState, type ButtonHTMLAttributes, type HTMLAttributes, type ReactNode } from "react";
import { NavLink, Outlet } from "react-router-dom";
import {
  Bot,
  ClipboardCheck,
  Cpu,
  DatabaseBackup,
  Download,
  FolderInput,
  History,
  Images,
  Inbox,
  LayoutDashboard,
  ListTodo,
  LogOut,
  PanelLeftClose,
  PanelLeftOpen,
  PenLine,
  UserCog,
  Users,
  type LucideIcon,
} from "lucide-react";
import { work } from "../api";
import { isStaff, useAuth } from "../auth";
import type { Role } from "../authTypes";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
  roles: Role[];
  badge?: "review";
}

const STAFF: Role[] = ["admin", "researcher"];
const ALL: Role[] = ["admin", "researcher", "annotator"];
const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Work",
    items: [
      { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true, roles: STAFF },
      { to: "/", label: "My work", icon: ListTodo, end: true, roles: ["annotator"] },
      { to: "/my", label: "My assignments", icon: ListTodo, roles: STAFF },
      { to: "/library", label: "Library", icon: Images, roles: STAFF },
      { to: "/annotate", label: "Annotate", icon: PenLine, roles: ALL },
      { to: "/review", label: "Review", icon: Inbox, roles: STAFF, badge: "review" },
    ],
  },
  {
    group: "Data",
    items: [
      { to: "/collection", label: "Collection", icon: FolderInput, roles: ["admin"] },
      { to: "/export", label: "Export", icon: Download, roles: STAFF },
      { to: "/benchmark", label: "Benchmark", icon: ClipboardCheck, roles: STAFF },
      { to: "/ai", label: "AI Transcription", icon: Bot, roles: STAFF },
      { to: "/models", label: "AI models", icon: Cpu, roles: STAFF },
    ],
  },
  {
    group: "Administration",
    items: [
      { to: "/admin/team", label: "Team & assignments", icon: Users, roles: ["admin"] },
      { to: "/admin/users", label: "Accounts", icon: UserCog, roles: ["admin"] },
      { to: "/admin/activity", label: "Activity log", icon: History, roles: ["admin"] },
      { to: "/admin/backups", label: "Backups", icon: DatabaseBackup, roles: ["admin"] },
    ],
  },
];

export function BrandMark({ size = "md" }: { size?: "md" | "lg" }) {
  const box = size === "lg" ? "size-12 rounded-xl" : "size-8 rounded-lg";
  const icon = size === "lg" ? "size-7" : "size-5";
  return (
    <div className={`grid shrink-0 place-items-center bg-accent-500/15 ring-1 ring-accent-500/40 ${box}`}>
      <svg viewBox="0 0 32 32" className={icon} aria-hidden>
        <rect x="7" y="3" width="18" height="26" rx="9" fill="none" stroke="currentColor" strokeWidth="2.5" className="text-accent-400" />
        <path d="M10.5 12.5h11M16 7.5v16" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" className="text-accent-400" />
      </svg>
    </div>
  );
}

/** Number of submissions waiting for review (reviewers only), refreshed every minute. */
function useReviewCount(enabled: boolean): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const load = () =>
      work
        .queue()
        .then((q) => alive && setN(q.submitted.length))
        .catch(() => {});
    void load();
    const t = setInterval(load, 60_000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [enabled]);
  return n;
}

const KEY = "tombstone.sidebar.collapsed";

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

export function Layout() {
  const { user, logout } = useAuth();
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const reviewCount = useReviewCount(isStaff(user));
  useEffect(() => {
    try {
      localStorage.setItem(KEY, collapsed ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
  }, [collapsed]);
  const groups = NAV.map((g) => ({ ...g, items: g.items.filter((i) => user && i.roles.includes(user.role)) })).filter(
    (g) => g.items.length,
  );

  return (
    <div className="flex h-full">
      <aside
        className={`flex shrink-0 flex-col border-r border-ink-800 bg-ink-900 transition-[width] duration-200 ${
          collapsed ? "w-16" : "w-60"
        }`}
      >
        <div className="flex h-14 items-center gap-2.5 border-b border-ink-800 px-4">
          <BrandMark />
          {!collapsed && (
            <div className="min-w-0 leading-tight">
              <div className="truncate text-sm font-semibold text-ink-100">Tombstone Studio</div>
              <div className="truncate text-[11px] text-ink-500">Ground truth annotation</div>
            </div>
          )}
        </div>

        <nav className="flex-1 space-y-4 overflow-y-auto p-2" aria-label="Main">
          {groups.map((g) => (
            <div key={g.group} className="space-y-1">
              {!collapsed && groups.length > 1 && (
                <div className="px-3 pt-1 text-[10px] font-semibold tracking-wider text-ink-600 uppercase">{g.group}</div>
              )}
              {g.items.map(({ to, label, icon: Icon, end, badge }) => (
                <NavLink
                  key={`${to}-${label}`}
                  to={to}
                  end={end}
                  title={collapsed ? label : undefined}
                  className={({ isActive }) =>
                    `flex items-center gap-3 rounded-md px-3 py-2 text-sm transition ${
                      isActive
                        ? "bg-accent-500/10 text-accent-300 ring-1 ring-accent-500/30"
                        : "text-ink-300 hover:bg-ink-800 hover:text-ink-100"
                    }`
                  }
                >
                  <span className="relative">
                    <Icon className="size-4.5 shrink-0" />
                    {badge === "review" && reviewCount > 0 && collapsed && (
                      <span className="absolute -top-1 -right-1 size-2 rounded-full bg-sky-400" />
                    )}
                  </span>
                  {!collapsed && <span className="flex-1 truncate">{label}</span>}
                  {!collapsed && badge === "review" && reviewCount > 0 && (
                    <span className="rounded-full bg-sky-500/20 px-1.5 text-[11px] font-medium text-sky-300" aria-label={`${reviewCount} waiting for review`}>
                      {reviewCount}
                    </span>
                  )}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>

        {user && (
          <div className="border-t border-ink-800 p-2">
            <NavLink
              to="/account"
              title={collapsed ? `${user.display_name} (${user.role_label})` : undefined}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-md px-2 py-2 text-sm transition ${isActive ? "bg-ink-800" : "hover:bg-ink-800"}`
              }
            >
              <span className="grid size-7 shrink-0 place-items-center rounded-full bg-ink-700 text-xs font-semibold text-ink-100 uppercase">
                {(user.display_name || user.username).slice(0, 1)}
              </span>
              {!collapsed && (
                <span className="min-w-0 flex-1 leading-tight">
                  <span className="block truncate text-ink-100">{user.display_name}</span>
                  <span className="block truncate text-[11px] text-ink-500">{user.role_label}</span>
                </span>
              )}
            </NavLink>
            <button
              onClick={() => void logout()}
              className="mt-1 flex w-full items-center gap-3 rounded-md px-3 py-2 text-sm text-ink-400 hover:bg-ink-800 hover:text-ink-100"
              title={collapsed ? "Sign out" : undefined}
            >
              <LogOut className="size-4.5 shrink-0" />
              {!collapsed && "Sign out"}
            </button>
          </div>
        )}

        <button
          onClick={() => setCollapsed((c) => !c)}
          className="m-2 flex items-center gap-3 rounded-md px-3 py-2 text-sm text-ink-400 hover:bg-ink-800 hover:text-ink-100"
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {collapsed ? <PanelLeftOpen className="size-4.5" /> : <PanelLeftClose className="size-4.5" />}
          {!collapsed && "Collapse"}
        </button>
      </aside>

      <main className="min-w-0 flex-1 overflow-hidden">
        <Outlet />
      </main>
    </div>
  );
}

export function Page({ title, subtitle, actions, children }: {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-6xl px-8 py-8">
        <header className="mb-6 flex items-end justify-between gap-4">
          <div>
            <h1 className="text-xl font-semibold text-ink-100">{title}</h1>
            {subtitle && <p className="mt-1 text-sm text-ink-400">{subtitle}</p>}
          </div>
          {actions}
        </header>
        {children}
      </div>
    </div>
  );
}

export function Card({
  children,
  className = "",
  ...rest
}: { children: ReactNode; className?: string } & HTMLAttributes<HTMLDivElement>) {
  return (
    <div {...rest} className={`rounded-xl border border-ink-800 bg-ink-900 p-5 ${className}`}>
      {children}
    </div>
  );
}

export function Button({
  variant = "secondary",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "ghost" | "danger" }) {
  const v = {
    primary: "bg-accent-600 text-white hover:bg-accent-500 disabled:bg-ink-700 disabled:text-ink-400",
    secondary: "bg-ink-800 text-ink-100 ring-1 ring-ink-700 hover:bg-ink-700 disabled:opacity-50",
    ghost: "text-ink-300 hover:bg-ink-800 hover:text-ink-100 disabled:opacity-40",
    danger: "bg-red-900/40 text-red-200 ring-1 ring-red-800 hover:bg-red-900/60",
  }[variant];
  return (
    <button
      {...props}
      className={`inline-flex items-center justify-center gap-2 rounded-md px-3.5 py-2 text-sm font-medium transition disabled:cursor-not-allowed ${v} ${className}`}
    />
  );
}

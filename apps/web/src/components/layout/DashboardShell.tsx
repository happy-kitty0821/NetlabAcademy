import { Sidebar } from "./Sidebar";
import { TopBar }  from "./TopBar";
import type { User } from "@/types/api";

interface DashboardShellProps {
  user:        User | null;
  title?:      string;
  onLogout?:   () => void;
  children:    React.ReactNode;
  fullscreen?: boolean;
}

export function DashboardShell({ user, title, onLogout, children, fullscreen = false }: DashboardShellProps) {
  return (
    <div className="flex h-screen overflow-hidden bg-surface">
      <Sidebar />
      <div className="flex flex-col flex-1 min-w-0 overflow-hidden">
        <TopBar user={user} title={title} onLogout={onLogout} />
        {/* relative: anything absolutely positioned in a page (an sr-only table
            header, say) is placed and clipped here, so it can't stretch the
            document, which focus could then scroll, shifting the whole shell. */}
        <main
          id="main-content"
          className={`relative flex-1 min-h-0 ${fullscreen ? "overflow-hidden" : "overflow-y-auto p-6"}`}
          tabIndex={-1}
        >
          {children}
        </main>
      </div>
    </div>
  );
}

import { cn } from "@/lib/utils";

type BadgeVariant = "default" | "success" | "warning" | "error" | "info" | "admin" | "instructor" | "student";

interface BadgeProps {
  variant?: BadgeVariant;
  children: React.ReactNode;
  className?: string;
}

const variantStyles: Record<BadgeVariant, string> = {
  default:     "bg-overlay text-fg-muted border-line",
  success:     "bg-ok/10 text-ok border-ok/25",
  warning:     "bg-warn/10 text-warn border-warn/25",
  error:       "bg-danger/10 text-danger border-danger/25",
  info:        "bg-accent-subtle text-accent border-accent/25",
  admin:       "bg-violet-50 text-violet-700 border-violet-200",
  instructor:  "bg-accent-subtle text-accent border-accent/25",
  student:     "bg-overlay text-fg-muted border-line",
};

export function Badge({ variant = "default", children, className }: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center px-2 py-0.5",
        "text-xs font-medium rounded",
        "border",
        variantStyles[variant],
        className
      )}
    >
      {children}
    </span>
  );
}

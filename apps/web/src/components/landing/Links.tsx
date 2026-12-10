/** The landing page's links: ink on yellow, or yellow on ink. */

import { IfRegistrationOpen } from "@/components/auth/RegistrationLinks";
import { cn } from "@/lib/utils";

export function LandingLink({ href, tone = "solid", size = "lg", children }: {
  href: string; tone?: "solid" | "line"; size?: "sm" | "lg"; children: React.ReactNode;
}) {
  return (
    <a href={href} data-ripple className={cn(
      "land-link inline-flex items-center justify-center rounded-md border-2 border-ink font-semibold hover:no-underline",
      size === "lg" ? "min-h-12 px-6 text-base" : "min-h-10 px-4 text-sm",
      tone === "solid" ? "bg-ink text-white" : "bg-transparent text-ink",
    )}>
      {children}
    </a>
  );
}

/** Sign-up and sign-in, following the platform's self-registration setting. */
export function AccountLinks() {
  return (
    <div className="flex flex-wrap gap-3">
      <IfRegistrationOpen closed={<LandingLink href="/login">Sign in</LandingLink>}>
        <LandingLink href="/register">Create an account</LandingLink>
        <LandingLink href="/login" tone="line">Sign in</LandingLink>
      </IfRegistrationOpen>
    </div>
  );
}

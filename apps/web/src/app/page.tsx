import type { Metadata } from "next";
import { Archivo } from "next/font/google";
import { Network } from "lucide-react";
import { IfRegistrationOpen } from "@/components/auth/RegistrationLinks";
import { Classroom } from "@/components/landing/Classroom";
import { Consoles } from "@/components/landing/Consoles";
import { Coverage } from "@/components/landing/Coverage";
import { Journey } from "@/components/landing/Journey";
import { LandingLink } from "@/components/landing/Links";
import { MotionRoot } from "@/components/landing/motion";
import { PlugIn } from "@/components/landing/PlugIn";
import { Rack } from "@/components/landing/Rack";
import { Reroute } from "@/components/landing/Reroute";
import { RippleLayer } from "@/components/ui/Ripple";
import "@/components/landing/landing.css";

// Variable width as well as weight: the headlines stretch.
const display = Archivo({ subsets: ["latin"], axes: ["wdth"], variable: "--font-display" });

export const metadata: Metadata = {
  title: { absolute: "NetLab Academy: a CCNA networking lab in your browser" },
  description:
    "Build networks of switches, routers and phones in your browser, configure them from an IOS-style " +
    "console and follow every packet. With assignments that check themselves, and exams.",
};

export default function HomePage() {
  return (
    <MotionRoot className={`${display.variable} min-h-screen bg-panel`}>
      <RippleLayer />
      <header className="bg-cable">
        <div className="mx-auto flex h-16 max-w-[1440px] items-center justify-between px-5 sm:px-8">
          <span className="flex items-center gap-2 text-base font-bold text-ink">
            <Network size={20} aria-hidden="true" /> NetLab Academy
          </span>
          <nav aria-label="Account" className="flex items-center gap-2">
            <LandingLink href="/login" tone="line" size="sm">Sign in</LandingLink>
            <span className="hidden sm:block">
              <IfRegistrationOpen><LandingLink href="/register" size="sm">Create an account</LandingLink></IfRegistrationOpen>
            </span>
          </nav>
        </div>
      </header>
      <main id="main-content">
        <Reroute />
        <Journey />
        <Consoles />
        <Rack />
        <Classroom />
        <Coverage />
        <PlugIn />
      </main>
      <footer className="bg-ink text-screen-muted">
        <div className="mx-auto flex max-w-[1440px] flex-wrap justify-between gap-x-8 gap-y-2 px-5 py-6 text-sm sm:px-8">
          <span>NetLab Academy</span>
          <span>Independent, and not affiliated with Cisco Systems. The simulator is our own software and doesn&apos;t run Cisco IOS.</span>
        </div>
      </footer>
    </MotionRoot>
  );
}

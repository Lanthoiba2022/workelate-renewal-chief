import type { Metadata } from "next";
import Link from "next/link";
import { connection } from "next/server";
import type { ReactNode } from "react";

import { HeaderNav } from "@/components/HeaderNav";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Chief · Are the 12 buses booked?", template: "%s · Chief" },
  description:
    "Offline, deterministic answers for the 12-bus renewal: what can be done about the buses, and what may be agreed on price.",
  robots: { index: false, follow: false },
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  // Every page is rendered per request so each one carries its own CSP nonce.
  await connection();

  return (
    <html lang="en-IN">
      <body className="flex min-h-screen flex-col">
        <a
          href="#main"
          className="sr-only z-50 rounded bg-white px-3 py-2 text-sm font-semibold text-brand-strong focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
        >
          Skip to content
        </a>
        <header className="border-b border-line bg-white">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-8 gap-y-2 px-4 py-3 sm:px-6">
            <Link href="/" className="flex items-baseline gap-2 rounded-md">
              <span className="text-base font-semibold tracking-tight text-ink">Chief</span>
              <span className="hidden text-sm text-ink-muted sm:inline">Are the 12 buses booked?</span>
            </Link>
            <HeaderNav />
          </div>
        </header>

        <main id="main" className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6">
          {children}
        </main>

        <footer className="border-t border-line">
          <div className="mx-auto max-w-6xl px-4 py-4 text-xs text-ink-muted sm:px-6">
            Answers come straight from the Chief command line, offline. Reminders and drafts are
            simulated: nothing is sent. All people and records are fictional.
          </div>
        </footer>
      </body>
    </html>
  );
}

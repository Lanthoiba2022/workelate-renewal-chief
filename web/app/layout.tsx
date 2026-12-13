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
        <header className="bg-brand text-white shadow">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 gap-y-3 px-4 py-3 sm:px-6">
            <Link href="/" className="flex items-center gap-2.5 rounded-md">
              <span
                aria-hidden="true"
                className="grid h-8 w-8 place-items-center rounded-lg bg-white text-base font-black text-brand"
              >
                C
              </span>
              <span className="leading-tight">
                <span className="block text-lg font-bold tracking-tight">Chief</span>
                <span className="block text-[0.6875rem] text-sky-100">Are the 12 buses booked?</span>
              </span>
            </Link>
            <HeaderNav />
            <p className="flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1 text-xs font-medium text-white ring-1 ring-white/25">
              <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-emerald-300" />
              Offline · deterministic · nothing is sent
            </p>
          </div>
        </header>

        <main id="main" className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6">
          {children}
        </main>

        <footer className="border-t border-line bg-white">
          <div className="mx-auto max-w-7xl px-4 py-4 text-xs text-ink-muted sm:px-6">
            Every answer on these pages is printed by the Chief command line and shown as it is.
            Reminders and drafts are simulated: nothing is sent, booked, signed or scheduled. All
            organisations, people and records are fictional.
          </div>
        </footer>
      </body>
    </html>
  );
}

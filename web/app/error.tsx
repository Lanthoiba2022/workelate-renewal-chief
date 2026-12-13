"use client";

import Link from "next/link";

/**
 * Shown when the engine cannot answer. The message is fixed wording: no
 * stack trace, command line or engine output ever reaches the page.
 */
export default function ErrorPage({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div className="mx-auto max-w-xl py-12">
      <section className="panel p-6" aria-labelledby="error-heading">
        <p className="eyebrow">Something went wrong</p>
        <h1 id="error-heading" className="mt-1 text-xl font-bold text-ink">
          This answer could not be produced right now
        </h1>
        <p className="mt-2 text-sm text-ink-soft">
          The engine did not return an answer for this page. Nothing was sent or changed. Try
          again, or go back to the overview.
        </p>
        <div className="mt-4 flex gap-3">
          <button
            type="button"
            onClick={reset}
            className="rounded-md bg-brand px-3 py-1.5 text-sm font-semibold text-white hover:bg-brand-strong"
          >
            Try again
          </button>
          <Link
            href="/"
            className="rounded-md px-3 py-1.5 text-sm font-semibold text-brand ring-1 ring-line hover:bg-slate-50"
          >
            Overview
          </Link>
        </div>
      </section>
    </div>
  );
}

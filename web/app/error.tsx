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
        <h1 id="error-heading" className="mt-1 text-xl font-semibold text-ink">
          This answer could not be produced right now
        </h1>
        <p className="mt-2 text-sm text-ink-soft">
          The engine did not return an answer for this page. Nothing was sent or changed. Try
          again, or go back to all questions.
        </p>
        <div className="mt-4 flex gap-3">
          <button
            type="button"
            onClick={reset}
            className="btn"
          >
            Try again
          </button>
          <Link
            href="/"
            className="btn-quiet"
          >
            All questions
          </Link>
        </div>
      </section>
    </div>
  );
}

import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { TaskCard } from "@/components/TaskCard";
import { thousands } from "@/lib/format";
import { getOpeningListing, getTaskPage } from "@/lib/server/data";
import { SIZE_LABELS, parseSize } from "@/lib/sizes";
import type { DatasetSize } from "@/lib/types";

interface PageProps {
  params: Promise<{ size: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const size = parseSize((await params).size);
  return { title: size ? `Overview · ${SIZE_LABELS[size].long}` : "Not found" };
}

function single(value: string | string[] | undefined): string {
  return typeof value === "string" ? value : "";
}

/** Only letters, digits, "-" and "_" are useful in a search for ids. */
function cleanQuery(value: string): string {
  return value.replace(/[^A-Za-z0-9_-]/g, "").slice(0, 64);
}

function pageHref(size: DatasetSize, query: string, page: number): string {
  const params = new URLSearchParams();
  if (query) params.set("q", query);
  if (page > 1) params.set("page", String(page));
  const search = params.toString();
  return search ? `/${size}?${search}` : `/${size}`;
}

export default async function OverviewPage({ params, searchParams }: PageProps) {
  const size = parseSize((await params).size);
  if (!size) notFound();
  const search = await searchParams;
  const query = cleanQuery(single(search.q));
  const requested = Number.parseInt(single(search.page), 10);
  const page = Number.isFinite(requested) && requested > 0 ? requested : 1;

  const [result, opening] = await Promise.all([
    getTaskPage(size, query, page),
    getOpeningListing(size),
  ]);
  const startQuestion = opening?.questions.find((q) => q.id === result.opening.question) ?? null;

  return (
    <div className="space-y-8">
      <section aria-labelledby="story" className="grid gap-6 lg:grid-cols-[1.4fr_1fr]">
        <div className="panel p-6">
          <p className="eyebrow">Pune · Tamarind Works · Copperleaf Coaches</p>
          <h1 id="story" className="mt-1 text-2xl font-bold tracking-tight text-ink">
            Are the 12 buses booked?
          </h1>
          <p className="mt-3 max-w-prose text-[0.9375rem] leading-relaxed text-ink-soft">
            Leena Das, the procurement lead, needs 12 night-shift buses for the Pune factory, and
            the supplier releases them at its cut-off unless a valid hold request reaches the
            booking desk in time, while a higher price still waits for approval. Chief answers
            each question using only the records that person could see at that moment, and keeps
            two decisions apart: what can be done about the buses, and what may be agreed on
            price.
          </p>
          <ul className="mt-4 flex flex-wrap gap-2 text-xs text-ink-muted">
            <li className="rounded-full bg-slate-100 px-2.5 py-1">Same input, same answer</li>
            <li className="rounded-full bg-slate-100 px-2.5 py-1">Every claim points to a record</li>
            <li className="rounded-full bg-slate-100 px-2.5 py-1">Drafts are for review only</li>
          </ul>
        </div>

        <div className="panel flex flex-col justify-between gap-4 p-6">
          <div>
            <p className="eyebrow">Dataset</p>
            <p className="mt-1 text-xl font-bold text-ink">{SIZE_LABELS[size].long}</p>
            <dl className="mt-3 grid grid-cols-2 gap-3">
              <div>
                <dt className="kv-label">Renewal tasks</dt>
                <dd className="text-2xl font-semibold text-ink tabular-nums">
                  {thousands(result.totalTasks)}
                </dd>
              </div>
              <div>
                <dt className="kv-label">Questions</dt>
                <dd className="text-2xl font-semibold text-ink tabular-nums">
                  {thousands(result.totalQuestions)}
                </dd>
              </div>
            </dl>
          </div>
          {opening && startQuestion ? (
            <div className="rounded-lg bg-brand-tint p-4">
              <p className="text-xs font-semibold text-brand-strong">★ Start here · the opening case</p>
              <p className="mt-1 text-sm text-ink">
                <span className="font-semibold">{startQuestion.viewerName ?? startQuestion.viewer}</span>{" "}
                asks at <span className="font-semibold">{startQuestion.clock}</span>:{" "}
                <span className="text-ink-soft">“{startQuestion.text}”</span>
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                <Link
                  href={`/${size}/q/${startQuestion.id}`}
                  className="rounded-md bg-brand px-3 py-1.5 text-sm font-semibold text-white hover:bg-brand-strong"
                >
                  Open the answer
                </Link>
                <Link
                  href={`/${size}/replay/${opening.task}`}
                  className="rounded-md bg-white px-3 py-1.5 text-sm font-semibold text-brand ring-1 ring-brand/30 hover:bg-slate-50"
                >
                  Replay the clock
                </Link>
              </div>
            </div>
          ) : null}
        </div>
      </section>

      <section aria-labelledby="renewals" className="space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h2 id="renewals" className="text-lg font-semibold text-ink">
              Renewals and their questions
            </h2>
            <p className="text-sm text-ink-muted">
              {query
                ? `${thousands(result.matchingTasks)} of ${thousands(result.totalTasks)} tasks match “${query}”.`
                : `${thousands(result.totalTasks)} tasks, the opening case first, then by earliest question.`}
            </p>
          </div>
          <form method="get" action={`/${size}`} role="search" className="flex items-center gap-2">
            <label htmlFor="q" className="sr-only">
              Filter by task id or question id
            </label>
            <input
              id="q"
              name="q"
              type="search"
              defaultValue={query}
              maxLength={64}
              pattern="[A-Za-z0-9_\-]*"
              placeholder="Task or question id, e.g. x29e2"
              className="w-72 rounded-md border border-slate-300 bg-white px-3 py-1.5 font-mono text-sm text-ink placeholder:font-sans placeholder:text-slate-500"
              autoComplete="off"
              spellCheck={false}
            />
            <button
              type="submit"
              className="rounded-md bg-brand px-3 py-1.5 text-sm font-semibold text-white hover:bg-brand-strong"
            >
              Filter
            </button>
            {query ? (
              <Link href={`/${size}`} className="text-sm font-medium text-brand hover:underline">
                Clear
              </Link>
            ) : null}
          </form>
        </div>

        {result.tasks.length === 0 ? (
          <div className="panel p-8 text-center text-sm text-ink-muted">
            No task or question id contains “{query}”.
          </div>
        ) : (
          <div className="space-y-4">
            {result.tasks.map((listing) => (
              <TaskCard
                key={listing.task}
                size={size}
                listing={listing}
                startQuestion={result.opening.question}
                highlight={query ? query.toLowerCase() : undefined}
              />
            ))}
          </div>
        )}

        {result.pages > 1 ? (
          <nav aria-label="Pages of tasks" className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm text-ink-muted">
              Page {result.page} of {result.pages}
            </p>
            <ul className="flex flex-wrap gap-1">
              {result.page > 1 ? (
                <li>
                  <Link
                    href={pageHref(size, query, result.page - 1)}
                    className="block rounded-md px-3 py-1.5 text-sm font-medium text-brand ring-1 ring-line hover:bg-white"
                  >
                    ← Previous
                  </Link>
                </li>
              ) : null}
              {Array.from({ length: result.pages }, (_, index) => index + 1).map((number) => (
                <li key={number}>
                  <Link
                    href={pageHref(size, query, number)}
                    aria-current={number === result.page ? "page" : undefined}
                    className={`block min-w-9 rounded-md px-2.5 py-1.5 text-center text-sm font-medium tabular-nums ${
                      number === result.page
                        ? "bg-brand text-white"
                        : "text-brand ring-1 ring-line hover:bg-white"
                    }`}
                  >
                    {number}
                  </Link>
                </li>
              ))}
              {result.page < result.pages ? (
                <li>
                  <Link
                    href={pageHref(size, query, result.page + 1)}
                    className="block rounded-md px-3 py-1.5 text-sm font-medium text-brand ring-1 ring-line hover:bg-white"
                  >
                    Next →
                  </Link>
                </li>
              ) : null}
            </ul>
          </nav>
        ) : null}
      </section>
    </div>
  );
}

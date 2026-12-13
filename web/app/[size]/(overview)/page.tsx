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
  return { title: size ? `Questions · ${SIZE_LABELS[size].long}` : "Not found" };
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
      <section aria-labelledby="story" className="space-y-4">
        <h1 id="story" className="text-2xl font-semibold tracking-tight text-ink">
          Are the 12 buses booked?
        </h1>
        <p className="max-w-2xl text-[0.9375rem] leading-relaxed text-ink-soft">
          Pick a question to see where the night-shift buses stand and what to do next. Each answer
          uses only the records the person asking could see at that moment, and keeps the buses
          and the price as two separate decisions.
        </p>
        {opening && startQuestion ? (
          <div className="panel flex flex-wrap items-center justify-between gap-4 p-5">
            <div className="min-w-0">
              <p className="text-xs font-medium text-ink-muted">Start here</p>
              <p className="mt-1 text-sm text-ink">
                <span className="font-medium">{startQuestion.viewerName ?? startQuestion.viewer}</span>{" "}
                <span className="text-ink-muted">at {startQuestion.clock}:</span> “{startQuestion.text}”
              </p>
            </div>
            <div className="flex shrink-0 gap-2">
              <Link href={`/${size}/q/${startQuestion.id}`} className="btn">
                Open the answer
              </Link>
              <Link href={`/${size}/replay/${opening.task}`} className="btn-quiet">
                Replay
              </Link>
            </div>
          </div>
        ) : null}
      </section>

      <section aria-labelledby="renewals" className="space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h2 id="renewals" className="text-base font-semibold text-ink">
              All questions
            </h2>
            <p className="text-sm text-ink-muted">
              {query
                ? `${thousands(result.matchingTasks)} of ${thousands(result.totalTasks)} renewals match “${query}”.`
                : `${thousands(result.totalQuestions)} questions across ${thousands(result.totalTasks)} renewals. The tag shows where the promised hold request stood.`}
            </p>
          </div>
          <form method="get" action={`/${size}`} role="search" className="flex items-center gap-2">
            <label htmlFor="q" className="sr-only">
              Find by task id or question id
            </label>
            <input
              id="q"
              name="q"
              type="search"
              defaultValue={query}
              maxLength={64}
              pattern="[A-Za-z0-9_\-]*"
              placeholder="Find a task or question id"
              className="w-64 rounded-md border border-line bg-white px-3 py-1.5 font-mono text-sm text-ink placeholder:font-sans placeholder:text-ink-muted"
              autoComplete="off"
              spellCheck={false}
            />
            <button type="submit" className="btn-quiet py-1.5">
              Find
            </button>
            {query ? (
              <Link href={`/${size}`} className="link text-sm">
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
          <div className="space-y-3">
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
                    className="block rounded-md px-3 py-1.5 text-sm text-ink-soft hover:bg-white hover:text-ink"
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
                        ? "bg-ink text-white"
                        : "text-ink-soft hover:bg-white hover:text-ink"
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
                    className="block rounded-md px-3 py-1.5 text-sm text-ink-soft hover:bg-white hover:text-ink"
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

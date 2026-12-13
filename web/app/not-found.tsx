import Link from "next/link";

export default function NotFound() {
  return (
    <div className="mx-auto max-w-xl py-12">
      <section className="panel p-6" aria-labelledby="missing-heading">
        <p className="eyebrow">Not found</p>
        <h1 id="missing-heading" className="mt-1 text-xl font-semibold text-ink">
          There is no such page, question or task
        </h1>
        <p className="mt-2 text-sm text-ink-soft">
          Datasets are 1000 or 10000, and question and task ids must appear in that dataset’s
          questions file.
        </p>
        <Link
          href="/"
          className="btn mt-4"
        >
          Go to all questions
        </Link>
      </section>
    </div>
  );
}

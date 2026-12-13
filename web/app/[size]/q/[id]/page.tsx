import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { BusesPanel } from "@/components/question/BusesPanel";
import { CheckerAnswer } from "@/components/question/CheckerAnswer";
import { EvidencePanel } from "@/components/question/EvidencePanel";
import { NextStepPanel } from "@/components/question/NextStepPanel";
import { PreparedPanel } from "@/components/question/PreparedPanel";
import { PricePanel } from "@/components/question/PricePanel";
import { QuestionHeader } from "@/components/question/QuestionHeader";
import { RefusalCard } from "@/components/question/RefusalCard";
import { SetAsidePanel } from "@/components/question/SetAsidePanel";
import { VerdictBanner } from "@/components/question/VerdictBanner";
import { getExplain } from "@/lib/server/data";
import { isValidId, parseSize } from "@/lib/sizes";
import { isGranted } from "@/lib/types";

interface PageProps {
  params: Promise<{ size: string; id: string }>;
}

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { size, id } = await params;
  return { title: parseSize(size) && isValidId(id) ? `Question ${id}` : "Not found" };
}

export default async function QuestionPage({ params }: PageProps) {
  const { size: rawSize, id } = await params;
  const size = parseSize(rawSize);
  if (!size || !isValidId(id)) notFound();

  const data = await getExplain(size, id);
  if (!data) notFound();

  if (!isGranted(data)) {
    return <RefusalCard size={size} data={data} />;
  }

  return (
    <div className="space-y-6">
      <QuestionHeader size={size} data={data} />
      <VerdictBanner data={data} />

      <div>
        <p className="mb-2 flex items-center gap-2 text-xs font-medium text-ink-muted">
          <span aria-hidden="true" className="h-px flex-1 bg-line" />
          Two separate decisions: holding the buses commits to no price, and no price is agreed here
          <span aria-hidden="true" className="h-px flex-1 bg-line" />
        </p>
        <div className="grid items-start gap-6 lg:grid-cols-2">
          <BusesPanel buses={data.buses} verdict={data.verdict} />
          <PricePanel price={data.price} />
        </div>
      </div>

      <NextStepPanel next={data.next} />
      <EvidencePanel evidence={data.evidence} />
      <SetAsidePanel setAside={data.set_aside} />
      <PreparedPanel prepared={data.prepared} />
      <CheckerAnswer answer={data.answer} />

      <div className="flex flex-wrap gap-3">
        <Link
          href={`/${size}/replay/${data.question.task.id}`}
          className="rounded-md bg-brand px-4 py-2 text-sm font-semibold text-white hover:bg-brand-strong"
        >
          Replay this renewal through the afternoon →
        </Link>
        <Link
          href={`/${size}`}
          className="rounded-md bg-white px-4 py-2 text-sm font-semibold text-brand ring-1 ring-line hover:bg-slate-50"
        >
          Back to all renewals
        </Link>
      </div>
    </div>
  );
}

import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { AnswerCard } from "@/components/question/AnswerCard";
import { BusesPanel } from "@/components/question/BusesPanel";
import { CheckerAnswer } from "@/components/question/CheckerAnswer";
import { EvidenceList } from "@/components/question/EvidenceList";
import { PreparedDrafts } from "@/components/question/PreparedDrafts";
import { PricePanel } from "@/components/question/PricePanel";
import { QuestionHeader } from "@/components/question/QuestionHeader";
import { RefusalCard } from "@/components/question/RefusalCard";
import { SetAsideList, TemptingMistakeNote } from "@/components/question/SetAside";
import { Disclosure } from "@/components/ui";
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

function count(n: number, noun: string): string {
  return `${n} ${noun}${n === 1 ? "" : "s"}`;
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

  const mistake = data.set_aside.tempting_mistake;

  return (
    <div className="space-y-6">
      <QuestionHeader size={size} data={data} />
      <AnswerCard data={data} />

      <div className="grid items-start gap-6 lg:grid-cols-2">
        <BusesPanel buses={data.buses} verdict={data.verdict} />
        <PricePanel price={data.price} />
      </div>

      {mistake ? <TemptingMistakeNote mistake={mistake} /> : null}

      <section aria-labelledby="details-heading" className="panel px-6 py-2">
        <h2 id="details-heading" className="sr-only">
          Details
        </h2>
        <Disclosure title="Evidence" hint={`${count(data.evidence.length, "record")} behind this answer`}>
          <EvidenceList evidence={data.evidence} />
        </Disclosure>
        <Disclosure title="Set aside" hint={`${count(data.set_aside.total, "record")} not counted, with reasons`}>
          <SetAsideList setAside={data.set_aside} />
        </Disclosure>
        <Disclosure title="Drafts for review" hint="Simulated, not sent">
          <PreparedDrafts prepared={data.prepared} />
        </Disclosure>
        <Disclosure title="Checker answer" hint="The five groups as printed">
          <CheckerAnswer answer={data.answer} />
        </Disclosure>
      </section>

      <Link href={`/${size}/replay/${data.question.task.id}`} className="btn-quiet">
        Replay this renewal through the afternoon →
      </Link>
    </div>
  );
}

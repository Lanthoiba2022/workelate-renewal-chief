import { notFound } from "next/navigation";
import type { ReactNode } from "react";

import { knownQuestion } from "@/lib/server/data";
import { isValidId, parseSize } from "@/lib/sizes";

/**
 * The question id must be well formed and present in the loaded questions
 * file. Checked here, above the loading boundary, so a bad id is a real 404.
 */
export default async function QuestionLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ size: string; id: string }>;
}) {
  const { size: rawSize, id } = await params;
  const size = parseSize(rawSize);
  if (!size || !isValidId(id) || !(await knownQuestion(size, id))) notFound();
  return children;
}

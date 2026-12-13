import { notFound } from "next/navigation";
import type { ReactNode } from "react";

import { knownTask } from "@/lib/server/data";
import { isValidId, parseSize } from "@/lib/sizes";

/**
 * The task id must be well formed and named by a question in the loaded
 * file. Checked above the loading boundary, so a bad id is a real 404.
 */
export default async function ReplayTaskLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ size: string; task: string }>;
}) {
  const { size: rawSize, task } = await params;
  const size = parseSize(rawSize);
  if (!size || !isValidId(task) || !(await knownTask(size, task))) notFound();
  return children;
}

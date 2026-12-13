import { notFound, redirect } from "next/navigation";

import { getOpeningCase, knownTask } from "@/lib/server/data";
import { parseSize } from "@/lib/sizes";

/** The replay index opens the engine's default case: the most asked-about task. */
export default async function ReplayIndex({ params }: { params: Promise<{ size: string }> }) {
  const size = parseSize((await params).size);
  if (!size) notFound();
  const opening = await getOpeningCase(size);
  if (!(await knownTask(size, opening.task))) notFound();
  redirect(`/${size}/replay/${opening.task}`);
}

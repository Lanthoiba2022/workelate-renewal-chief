import { notFound } from "next/navigation";
import type { ReactNode } from "react";

import { parseSize } from "@/lib/sizes";

/**
 * Validates the dataset size before anything streams, so an unknown size is
 * a real 404 and never reaches the engine.
 */
export default async function SizeLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ size: string }>;
}) {
  if (!parseSize((await params).size)) notFound();
  return children;
}

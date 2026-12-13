import "server-only";

import { NextResponse } from "next/server";

import { isValidId, parseSize } from "@/lib/sizes";
import type { DatasetSize } from "@/lib/types";

import { ChiefError } from "./python";

export function jsonError(status: number, message: string): NextResponse {
  return NextResponse.json({ error: message }, { status });
}

/** Read `size` and one id parameter; anything malformed is a 400. */
export function readParams(
  url: string,
  idName: string,
): { size: DatasetSize; id: string } | NextResponse {
  const params = new URL(url).searchParams;
  const size = parseSize(params.get("size"));
  if (!size) return jsonError(400, "size must be 1000 or 10000");
  const id = params.get(idName);
  if (!isValidId(id)) return jsonError(400, `${idName} must be 1 to 64 letters, digits, "-" or "_"`);
  return { size, id };
}

/** A failure as a clean JSON message, never a stack trace. */
export function failure(error: unknown): NextResponse {
  if (error instanceof ChiefError) return jsonError(502, error.publicMessage);
  return jsonError(500, "The answer could not be produced.");
}

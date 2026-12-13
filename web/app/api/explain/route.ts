import { NextResponse } from "next/server";

import { failure, jsonError, readParams } from "@/lib/server/api";
import { getExplain } from "@/lib/server/data";

/** GET /api/explain?size=1000&id=<question id>: the engine's explain JSON, unchanged. */
export async function GET(request: Request) {
  const params = readParams(request.url, "id");
  if (params instanceof NextResponse) return params;
  try {
    const data = await getExplain(params.size, params.id);
    if (!data) return jsonError(404, "No question with that id in this dataset");
    return NextResponse.json(data);
  } catch (error) {
    return failure(error);
  }
}

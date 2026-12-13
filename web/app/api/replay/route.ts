import { NextResponse } from "next/server";

import { failure, jsonError, readParams } from "@/lib/server/api";
import { getReplay } from "@/lib/server/data";

/** GET /api/replay?size=1000&task=<task id>: the engine's replay JSON, unchanged. */
export async function GET(request: Request) {
  const params = readParams(request.url, "task");
  if (params instanceof NextResponse) return params;
  try {
    const data = await getReplay(params.size, params.id);
    if (!data) return jsonError(404, "No task with that id in this dataset");
    return NextResponse.json(data);
  } catch (error) {
    return failure(error);
  }
}

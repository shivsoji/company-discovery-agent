import { NextResponse } from "next/server";

/** Optional proxy to the FastAPI agent service.
 *  Keeps the browser talking to same-origin only (no CORS, no keys in the client).
 *  Set AGENT_SERVICE_URL in Cloud Run; leave unset while mocking. */
export async function POST(req: Request) {
  const upstream = process.env.AGENT_SERVICE_URL;
  if (!upstream) {
    return NextResponse.json(
      { answer_text: "No AGENT_SERVICE_URL configured. Keep mock mode on in agent.config.ts." },
      { status: 200 }
    );
  }
  const body = await req.text();
  const res = await fetch(`${upstream}/invoke`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body
  });
  return new NextResponse(await res.text(), {
    status: res.status,
    headers: { "Content-Type": "application/json" }
  });
}

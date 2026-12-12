import type { AgentConfig, AgentResponse } from "./types";

/** Deterministic mock so the UI demos before any backend exists.
    Mirrors the charter: statutory/salary topics escalate regardless of confidence. */
function mockResponse(q: string): AgentResponse {
  const statutory = /(salary|ctc|in-hand|take home|increment|bonus)/i.test(q);
  if (statutory) {
    return {
      answer_text:
        "I can't answer questions about salary or CTC break-up. I've sent this to HR Ops \u2014 someone will get back to you.",
      needs_human: true,
      confidence: 0.31,
      unresolved_reason: "Salary / statutory topic \u2014 always human-reviewed",
      suggested_next_action: "HR Ops will respond on this thread."
    };
  }
  if (/pf|provident/i.test(q)) {
    return {
      answer_text:
        "Your PF enrolment starts from your date of joining. Submit Form 11, your Aadhaar-linked UAN (if you have one), a cancelled cheque and your previous employer's exit details before the payroll cut-off on the 20th.",
      citations: [{ doc_id: "HR-POL-PF-2026", section: "3.2 New joiner enrolment", snippet: "Enrolment is effective from date of joining." }],
      confidence: 0.91,
      suggested_next_action: "Upload Form 11 in ESS > My Documents."
    };
  }
  return {
    answer_text:
      "Here's what the policy says. (Mock response \u2014 set NEXT_PUBLIC_MOCK=false and point NEXT_PUBLIC_AGENT_API at your FastAPI service for live answers.)",
    citations: [{ doc_id: "HR-POL-GEN-2026", section: "1.1 Scope" }],
    confidence: 0.78
  };
}

export async function callAgent(cfg: AgentConfig, query: string): Promise<AgentResponse> {
  if (cfg.api.mock) {
    await new Promise((r) => setTimeout(r, 550));
    return mockResponse(query);
  }
  const res = await fetch(cfg.api.endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query })
  });
  if (!res.ok) throw new Error(`Agent service returned ${res.status}`);
  return (await res.json()) as AgentResponse;
}

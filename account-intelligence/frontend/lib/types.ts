/* Contract types — mirror the Pydantic models on the FastAPI side.
   Charter fields 9 & 10 become these. Keep them in sync with the backend. */

export type Archetype =
  | "Extractor" | "Validator" | "Advisor" | "Sentinel" | "Copilot" | "Orchestrator";
export type Autonomy = "Suggest" | "Approve-to-Act";
export type Risk = "Low" | "Medium" | "High";
export type Renderer = "answer" | "citations" | "confidence" | "table" | "json";

export interface AgentConfig {
  name: string;
  catalogueRef: string;
  archetype: Archetype;
  tagline: string;
  autonomy: Autonomy;
  risk: Risk;
  surface: "chat" | "dashboard";
  suggestedPrompts: string[];
  escalation: { label: string; note: string };
  renderers: Renderer[];
  api: { endpoint: string; mock: boolean };
  dataNotice: string;
}

export interface Citation { doc_id: string; section?: string; snippet?: string; }

/** The standard agent response envelope. Every programme agent returns this. */
export interface AgentResponse {
  answer_text: string;
  citations?: Citation[];
  confidence?: number;
  needs_human?: boolean;
  suggested_next_action?: string;
  unresolved_reason?: string;
  table?: { columns: string[]; rows: (string | number)[][] };
  raw?: unknown;
}

export interface Turn { id: string; role: "user" | "agent"; text?: string; response?: AgentResponse; }

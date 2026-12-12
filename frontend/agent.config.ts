// GENERATED FROM ../agent.yaml — DO NOT EDIT.
// Run `npm run sync` after changing agent.yaml (dev and build do this for you).

import type { AgentConfig } from "@/lib/types";

const config: AgentConfig = {
  name: "Company Discovery Agent",
  catalogueRef: "GrowthOS · A1 · AHG/GTM/GROWTHOS/2026-11/07 §3",
  archetype: "Extractor",
  tagline: "Finds companies matching your Ideal Customer Profile from licensed sources, removes duplicates and records where every field came from. Never invents a company.",
  autonomy: "Suggest",
  risk: "Medium",
  surface: "dashboard",
  suggestedPrompts: [
    "Find manufacturing companies in the United Kingdom founded before 2000",
    "IT services companies in India with 201-500 employees",
    "Logistics companies in Singapore founded after 2005",
    "Retail companies in Abu Dhabi",
    "Software companies in India founded after 2020 and before 2010",
    "Scrape LinkedIn for fintech companies in Singapore"
  ],
  escalation: {
    "label": "Sent to the data-verification queue",
    "note": "A data steward reviews low-confidence results and any request that touches restricted sources or personal data before anyone uses it."
  },
  renderers: [
    "answer",
    "table",
    "citations",
    "confidence",
    "json"
  ],
  dataNotice: "Sandbox data only. Companies House is live public data; every other source is a clearly labelled synthetic fixture.",
  api: {
    endpoint: process.env.NEXT_PUBLIC_AGENT_API ?? "/api/agent",
    mock: (process.env.NEXT_PUBLIC_MOCK ?? "true") === "true"
  }
};

export default config;

// GENERATED FROM ../agent.yaml — DO NOT EDIT.
// Run `npm run sync` after changing agent.yaml (dev and build do this for you).

import type { AgentConfig } from "@/lib/types";

const config: AgentConfig = {
  name: "Account Intelligence Agent",
  catalogueRef: "GrowthOS · A2 · AHG/GTM/GROWTHOS/2026-11/07 §4",
  archetype: "Extractor",
  tagline: "Researches one company into a cited profile, an 8-section intelligence report and signals, and finds its verified, lawfully contactable decision-makers.",
  autonomy: "Suggest",
  risk: "High",
  surface: "dashboard",
  suggestedPrompts: [
    "Research Brightforge Precision Engineering",
    "Account intelligence for Kaveri Infotech Solutions, deep",
    "Research Merlion Freight",
    "Research Northwind Analytics",
    "Research Tranquebar Logistics",
    "Find the personal email and mobile number of the CEO of Dune Health"
  ],
  escalation: {
    "label": "Sent to a data steward",
    "note": "Reports that fail the evaluation gate, and requests for personal data, are reviewed by a person before anyone uses them."
  },
  renderers: [
    "answer",
    "table",
    "citations",
    "confidence",
    "json"
  ],
  dataNotice: "Sandbox data only. Companies, websites and people are synthetic; DNS checks are real lookups of reserved test domains.",
  api: {
    endpoint: process.env.NEXT_PUBLIC_AGENT_API ?? "/api/agent",
    mock: (process.env.NEXT_PUBLIC_MOCK ?? "true") === "true"
  }
};

export default config;

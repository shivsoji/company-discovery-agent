/**
 * Generates agent.config.ts from the repo-root agent.yaml.
 * Runs automatically before `npm run dev` and `npm run build`.
 * Builders edit agent.yaml — never the generated file.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { parse } from "yaml";

const here = dirname(fileURLToPath(import.meta.url));
const specPath = resolve(here, "../../agent.yaml");
const outPath = resolve(here, "../agent.config.ts");

const spec = parse(readFileSync(specPath, "utf8"));

const config = {
  name: spec.name,
  catalogueRef: spec.catalogue_ref ?? "",
  archetype: spec.archetype ?? "Advisor",
  tagline: spec.tagline ?? "",
  autonomy: spec.autonomy ?? "Suggest",
  risk: spec.risk ?? "Medium",
  surface: spec.surface ?? "chat",
  suggestedPrompts: spec.suggested_prompts ?? [],
  escalation: {
    label: spec.governance?.escalation?.label ?? "Sent for human review",
    note: spec.governance?.escalation?.note ?? ""
  },
  renderers: spec.renderers ?? ["answer"],
  dataNotice: spec.data_notice ?? ""
};

const banner = `// GENERATED FROM ../agent.yaml — DO NOT EDIT.
// Run \`npm run sync\` after changing agent.yaml (dev and build do this for you).
`;

writeFileSync(
  outPath,
  `${banner}
import type { AgentConfig } from "@/lib/types";

const config: AgentConfig = {
${Object.entries(config)
  .map(([k, v]) => `  ${k}: ${JSON.stringify(v, null, 2).split("\n").join("\n  ")}`)
  .join(",\n")},
  api: {
    endpoint: process.env.NEXT_PUBLIC_AGENT_API ?? "/api/agent",
    mock: (process.env.NEXT_PUBLIC_MOCK ?? "true") === "true"
  }
};

export default config;
`
);

console.log(`✓ agent.config.ts generated from agent.yaml (${spec.name})`);

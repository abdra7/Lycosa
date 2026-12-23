import { nodeModelNames, type NodeInfo, type NodeModel, type NodeModels } from "../../api/types";

export interface ModelOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export const abilities = (m: NodeModel): string[] =>
  [m.tools && "tools", m.vision && "vision", m.thinking && "reasoning"].filter((a): a is string => !!a);

function modelLabel(m: NodeModel): string {
  if (m.can_chat === false) return `${m.name} (can't answer prompts)`;
  const facts = [m.size_gb ? `${m.size_gb} GB` : null, ...abilities(m), m.remote ? "leaves this computer" : null];
  return [m.name, ...facts.filter(Boolean)].join(" · ");
}

/** One computer's models; those that can't answer are shown, not hidden. */
export const nodeModelOptions = (data: NodeModels): ModelOption[] =>
  data.runtimes.flatMap((r) =>
    r.models.map((m) => ({
      value: m.name,
      label: modelLabel(m) + (data.runtimes.length > 1 ? ` · ${r.name}` : ""),
      disabled: m.can_chat === false,
    })),
  );

/** With no computer chosen: every online computer's models, and where they are. */
export function anyNodeModelOptions(nodes: NodeInfo[]): ModelOption[] {
  const where = new Map<string, string[]>();
  for (const node of nodes) for (const name of new Set(nodeModelNames(node))) where.set(name, [...(where.get(name) ?? []), node.name]);
  return [...where].map(([name, on]) => ({ value: name, label: `${name} · ${on.join(", ")}` }));
}

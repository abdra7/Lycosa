import { nodeModelNames, type FitVerdict, type NodeInfo, type NodeModel, type NodeModels, type NodeProgram } from "../../api/types";

export interface ModelOption {
  /** The model's name, or with its program when two programs hold that name. */
  value: string;
  label: string;
  disabled?: boolean;
  model: string;
  /** Set only when the name alone doesn't say which program runs it. */
  runtime: string | null;
}

/** Whether a model fits the memory of its computer. */
export const FIT_LABEL: Record<FitVerdict, string> = {
  gpu: "Fits on the GPU",
  partial: "Partly on the GPU",
  cpu: "CPU only",
  no: "Doesn't fit",
};

export const programLabel = (p: NodeProgram) => p.label ?? p.name;

export const abilities = (m: NodeModel): string[] =>
  [m.tools && "tools", m.vision && "vision", m.thinking && "reasoning"].filter((a): a is string => !!a);

function modelLabel(m: NodeModel): string {
  if (m.can_chat === false) return `${m.name} (can't answer prompts)`;
  const facts = [m.size_gb ? `${m.size_gb} GB` : null, ...abilities(m), m.remote ? "leaves this computer" : null];
  return [m.name, ...facts.filter(Boolean)].join(" · ");
}

/** One computer's models; those that can't answer are shown, not hidden. */
export function nodeModelOptions(data: NodeModels): ModelOption[] {
  const holders = new Map<string, number>();
  for (const r of data.runtimes) for (const m of r.models) holders.set(m.name, (holders.get(m.name) ?? 0) + 1);
  const several = data.runtimes.filter((r) => r.models.length).length > 1;
  return data.runtimes.flatMap((r) =>
    r.models.map((m) => {
      const runtime = (holders.get(m.name) ?? 0) > 1 ? r.name : null;
      return {
        value: runtime ? `${runtime} ${m.name}` : m.name,
        label: modelLabel(m) + (several ? ` · ${programLabel(r)}` : "") + (r.answering === false ? " · not answering" : ""),
        disabled: m.can_chat === false,
        model: m.name,
        runtime,
      };
    }),
  );
}

/** The option of a saved choice; without a saved program, the first with that name. */
export const optionOf = (options: ModelOption[], model: string | null, runtime?: string | null) =>
  options.find((o) => o.model === model && (!runtime || !o.runtime || o.runtime === runtime));

/** With no computer chosen: every online computer's models, and where they are. */
export function anyNodeModelOptions(nodes: NodeInfo[]): ModelOption[] {
  const where = new Map<string, string[]>();
  for (const node of nodes) for (const name of new Set(nodeModelNames(node))) where.set(name, [...(where.get(name) ?? []), node.name]);
  return [...where].map(([name, on]) => ({ value: name, label: `${name} · ${on.join(", ")}`, model: name, runtime: null }));
}

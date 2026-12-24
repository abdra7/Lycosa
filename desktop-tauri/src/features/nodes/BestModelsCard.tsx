import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useRecommendationsV2 } from "../../api/queries";
import type { ModelRecommendationV2, NodeInfo, ProgramAdvice, RecommendationsV2, UseCase } from "../../api/types";
import { Icon } from "../../components/icons";
import { Button, Card, Chip, Segmented, SelectField, Spinner, useCopy } from "../../components/ui";
import { openOfficialLink, RUNTIME_DOWNLOADS } from "../../ipc/links";
import { useToast } from "../../state/toast";
import { FIT_LABEL } from "./modelOptions";

const SPEED_LABEL = { fast: "fast", usable: "usable speed", slow: "slow" } as const;

const USE_CASE_LABEL: Record<UseCase, string> = {
  chat: "Chat",
  coding: "Coding",
  vision: "Vision",
  reasoning: "Reasoning",
};

const CONTEXTS = [
  { value: "4096", label: "4K tokens (Ollama's default)" },
  { value: "8192", label: "8K tokens" },
  { value: "16384", label: "16K tokens" },
  { value: "32768", label: "32K tokens" },
  { value: "131072", label: "128K tokens" },
];

type Filter = "all" | UseCase;

/** "Best models for this computer": the top pick per use case, each with its
 * fit, estimated memory and why, and "Get it" opening the official page.
 * Lycosa never downloads models; Rescan picks up what the user installed
 * (Sprint 17 Phase C, ADR-044). */
export function BestModelsCard({ node }: { node: NodeInfo }) {
  const [filter, setFilter] = useState<Filter>("all");
  const [context, setContext] = useState(4096);
  const [showAll, setShowAll] = useState(false);
  const recs = useRecommendationsV2(node.id, filter === "all" ? null : filter, context);
  const toast = useToast();
  const queries = useQueryClient();
  const [rescanning, setRescanning] = useState(false);
  const online = node.status === "online";

  const open = async (url: string) => {
    try {
      if (!(await openOfficialLink(url))) toast.show(`Could not open your browser. Visit ${url}`, "error");
    } catch (e) {
      toast.show(friendly(e), "error");
    }
  };

  const rescan = async () => {
    setRescanning(true);
    try {
      const models = await api.rescanNodeModels(node.id);
      toast.show(`${node.name} has ${models.length} model${models.length === 1 ? "" : "s"} installed`);
    } catch (e) {
      toast.show(friendly(e), "error");
    } finally {
      void queries.invalidateQueries({ queryKey: ["nodes", node.id] });
      setRescanning(false);
    }
  };

  return (
    <Card title="Best models for this computer" icon="sparkle">
      <div className="stack-8">
        <p className="small muted">
          Models that fit this computer, picked by fit and quality. Get one from its official page, then rescan. Lycosa never
          downloads models.
        </p>
        <div className="row" style={{ flexWrap: "wrap", gap: 8, alignItems: "flex-end" }}>
          <Segmented<Filter>
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: "All" },
              { value: "chat", label: "Chat" },
              { value: "coding", label: "Coding" },
              { value: "vision", label: "Vision" },
              { value: "reasoning", label: "Reasoning" },
            ]}
          />
          <div style={{ minWidth: 200 }}>
            <SelectField label="Context" value={String(context)} onChange={(v) => setContext(Number(v))} options={CONTEXTS} />
          </div>
        </div>
        {recs.isPending ? (
          <Spinner />
        ) : recs.isError ? (
          <p className="error-text">Failed: {friendly(recs.error)}</p>
        ) : (
          <Body
            data={recs.data}
            filter={filter}
            showAll={showAll}
            onShowAll={() => setShowAll(!showAll)}
            online={online}
            rescanning={rescanning}
            onRescan={() => void rescan()}
            onOpen={(url) => void open(url)}
          />
        )}
      </div>
    </Card>
  );
}

function Body({
  data,
  filter,
  showAll,
  onShowAll,
  online,
  rescanning,
  onRescan,
  onOpen,
}: {
  data: RecommendationsV2;
  filter: Filter;
  showAll: boolean;
  onShowAll: () => void;
  online: boolean;
  rescanning: boolean;
  onRescan: () => void;
  onOpen: (url: string) => void;
}) {
  const machine = data.machine;
  const picks = data.models.filter((m) => m.top_pick_for.length > 0 && (filter === "all" || m.top_pick_for.includes(filter)));
  const rest = data.models.filter((m) => !picks.includes(m));
  // the programs this computer has; an older controller knows only Ollama
  const programs: ProgramAdvice[] = data.programs ?? (data.ollama_installed ? [{ id: "ollama", label: "Ollama", takes: "ollama" }] : []);
  const noProgram = programs.length === 0;
  const nothingFits = data.models.length > 0 && data.models.every((m) => m.verdict === "no");
  const usingGpu = machine.gpu_backend
    ? `${machine.gpu_devices.join(" + ")} (${machine.gpu_usable_gb} GB usable${machine.gpu_unified ? ", shared with RAM" : ""})`
    : "the CPU";
  return (
    <div className="stack-8">
      <p className="small">
        Estimating for {usingGpu} and {machine.ram_usable_gb} GB of RAM for models
        {machine.uses_your_settings ? " · includes values set by you" : ""} · confidence {machine.confidence}
      </p>
      {data.notes.map((n) => (
        <p key={n} className="small muted">
          {n}
        </p>
      ))}
      <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
        {noProgram && (
          <>
            <Button variant="outlined" onClick={() => onOpen(data.runtime_downloads.ollama ?? RUNTIME_DOWNLOADS.ollama)}>
              Get Ollama
            </Button>
            <Button variant="outlined" onClick={() => onOpen(data.runtime_downloads.lmstudio ?? RUNTIME_DOWNLOADS.lmstudio)}>
              Get LM Studio
            </Button>
            <Button variant="outlined" onClick={() => onOpen(data.runtime_downloads["llama.cpp"] ?? RUNTIME_DOWNLOADS.llamacpp)}>
              Get llama.cpp
            </Button>
          </>
        )}
        <Button variant="outlined" busy={rescanning} disabled={!online || rescanning} onClick={onRescan}>
          Rescan models
        </Button>
      </div>
      {noProgram && (
        <p className="small muted">
          This computer has no program that runs models. Install one of these on it, from its official page. Lycosa then finds it by itself.
        </p>
      )}
      {programs.length > 0 && programs.every((p) => p.takes === "none") && (
        <p className="small muted">
          Lycosa's list has no downloads for {programs.map((p) => p.label).join(" or ")}. Load a model there as its own documentation says; the
          names below say what fits.
        </p>
      )}
      {!online && <p className="small muted">This computer is offline. Bring its agent online to rescan.</p>}
      {nothingFits ? (
        <p className="small">
          No model in Lycosa's list fits this computer. Use another computer for the models, or connect a cloud account under Providers.
        </p>
      ) : (
        picks.length === 0 && <p className="small">No model in the catalog fits this computer.</p>
      )}
      {picks.map((m) => (
        <ModelRow key={m.id} model={m} pick programs={programs} onOpen={onOpen} />
      ))}
      {rest.length > 0 && (
        <div>
          <Button variant="text" onClick={onShowAll} aria-expanded={showAll}>
            {showAll ? "Show fewer" : `Show all (${rest.length} more)`}
          </Button>
        </div>
      )}
      {showAll && rest.map((m) => <ModelRow key={m.id} model={m} programs={programs} onOpen={onOpen} />)}
      <p className="small muted">Catalog checked {data.catalog_checked}. Speeds are classes, not promises.</p>
    </div>
  );
}

/** How to get a model into the programs this computer has. */
function HowToGet({ model, programs }: { model: ModelRecommendationV2; programs: ProgramAdvice[] }) {
  const copy = useCopy();
  const pull = `ollama pull ${model.tag}`;
  const loaders = programs.filter((p) => p.takes === "gguf").map((p) => p.label);
  return (
    <>
      {programs.some((p) => p.takes === "ollama") && (
        <div className="row small" style={{ flexWrap: "wrap", gap: 6 }}>
          <span className="mono" style={{ overflowWrap: "anywhere" }}>
            {pull}
          </span>
          <Button variant="text" icon="copy" aria-label={`Copy the command for ${model.name}`} onClick={() => void copy(pull)}>
            Copy
          </Button>
        </div>
      )}
      {loaders.length > 0 && (
        <div className="small muted">
          {model.links.huggingface
            ? `For ${loaders.join(" or ")}: download its GGUF file from Hugging Face.`
            : `Lycosa's list has no official GGUF file of it for ${loaders.join(" or ")}.`}
        </div>
      )}
    </>
  );
}

function ModelRow({ model, pick, programs, onOpen }: { model: ModelRecommendationV2; pick?: boolean; programs: ProgramAdvice[]; onOpen: (url: string) => void }) {
  const runnable = model.verdict !== "no";
  const color = model.installed
    ? "var(--success)"
    : pick
      ? "var(--warning)"
      : runnable
        ? "var(--text-2)"
        : "var(--text-3, var(--text-2))";
  return (
    <div className="row top" data-testid={`model-${model.id}`} style={{ opacity: runnable ? 1 : 0.75 }}>
      <span style={{ color }}>
        <Icon name={model.installed ? "check" : pick ? "star" : runnable ? "circle" : "block"} />
      </span>
      <div className="grow stack-4">
        <div>
          <strong>{model.name}</strong>
          {pick && ` · best for ${model.top_pick_for.map((c) => USE_CASE_LABEL[c].toLowerCase()).join(", ")}`}
        </div>
        <div className="row" style={{ flexWrap: "wrap", gap: 4 }}>
          <Chip small>{FIT_LABEL[model.verdict]}</Chip>
          {model.speed && <Chip small>{SPEED_LABEL[model.speed]}</Chip>}
          {runnable && (
            <Chip small title="Estimated memory while running">
              {model.memory_low_gb}–{model.memory_high_gb} GB
            </Chip>
          )}
          <Chip small title={`${model.quant} · ${model.tag}`}>
            {model.size_gb} GB download
          </Chip>
          {model.tools && <Chip small>tools</Chip>}
          {model.vision && <Chip small>vision</Chip>}
          {model.thinking && <Chip small>thinking</Chip>}
          {model.uses_your_settings && <Chip small>uses your settings</Chip>}
        </div>
        <div className="small muted">{model.why}</div>
        {model.note && <div className="small">{model.note}</div>}
        {model.warnings.map((w) => (
          <div key={w} className="small" style={{ color: "var(--warning-text)" }}>
            {w}
          </div>
        ))}
        <div className="small muted">
          {model.license} · <span className="mono">{model.tag}</span>
        </div>
        {pick && runnable && !model.installed && <HowToGet model={model} programs={programs} />}
      </div>
      <div className="col" style={{ gap: 4, alignItems: "flex-end" }}>
        {model.installed ? (
          <Chip small>Installed</Chip>
        ) : (
          runnable && (
            <Button variant="outlined" aria-label={`Get ${model.name}`} onClick={() => onOpen(model.links.ollama)}>
              Get it
            </Button>
          )
        )}
        {model.links.huggingface && runnable && !model.installed && (
          <Button variant="text" aria-label={`${model.name} on Hugging Face`} onClick={() => onOpen(model.links.huggingface!)}>
            Hugging Face
          </Button>
        )}
      </div>
    </div>
  );
}

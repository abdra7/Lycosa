import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useRecommendationsV2 } from "../../api/queries";
import type { FitVerdict, ModelRecommendationV2, NodeInfo, RecommendationsV2, UseCase } from "../../api/types";
import { Icon } from "../../components/icons";
import { Button, Card, Chip, Segmented, SelectField, Spinner } from "../../components/ui";
import { openOfficialLink, RUNTIME_DOWNLOADS } from "../../ipc/links";
import { useToast } from "../../state/toast";

const VERDICT_LABEL: Record<FitVerdict, string> = {
  gpu: "Fits on the GPU",
  partial: "Partly on the GPU",
  cpu: "CPU only",
  no: "Doesn't fit",
};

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
        {!data.ollama_installed && (
          <>
            <Button variant="outlined" onClick={() => onOpen(data.runtime_downloads.ollama ?? RUNTIME_DOWNLOADS.ollama)}>
              Get Ollama
            </Button>
            {data.runtime_downloads.lmstudio && (
              <Button variant="text" onClick={() => onOpen(data.runtime_downloads.lmstudio!)}>
                LM Studio
              </Button>
            )}
          </>
        )}
        <Button variant="outlined" busy={rescanning} disabled={!online || rescanning} onClick={onRescan}>
          Rescan models
        </Button>
      </div>
      {!data.ollama_installed && (
        <p className="small muted">Ollama is not installed on this computer. Install it from its official page, then rescan.</p>
      )}
      {!online && <p className="small muted">This computer is offline. Bring its agent online to rescan.</p>}
      {picks.length === 0 && <p className="small">No model in the catalog fits this computer.</p>}
      {picks.map((m) => (
        <ModelRow key={m.id} model={m} pick onOpen={onOpen} />
      ))}
      {rest.length > 0 && (
        <div>
          <Button variant="text" onClick={onShowAll} aria-expanded={showAll}>
            {showAll ? "Show fewer" : `Show all (${rest.length} more)`}
          </Button>
        </div>
      )}
      {showAll && rest.map((m) => <ModelRow key={m.id} model={m} onOpen={onOpen} />)}
      <p className="small muted">Catalog checked {data.catalog_checked}. Speeds are classes, not promises.</p>
    </div>
  );
}

function ModelRow({ model, pick, onOpen }: { model: ModelRecommendationV2; pick?: boolean; onOpen: (url: string) => void }) {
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
          <Chip small>{VERDICT_LABEL[model.verdict]}</Chip>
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

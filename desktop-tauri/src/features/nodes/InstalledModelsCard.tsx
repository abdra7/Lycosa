import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useNodeModels } from "../../api/queries";
import type { NodeInfo, NodeModel, NodeModels } from "../../api/types";
import { Button, Card, Chip, SelectField, Spinner } from "../../components/ui";
import { useToast } from "../../state/toast";
import { abilities, nodeModelOptions, optionOf, programLabel } from "./modelOptions";

/** The models this computer's own programs can run, and the one it uses when a
 * session names none (Sprint 18). */
export function InstalledModelsCard({ node }: { node: NodeInfo }) {
  const models = useNodeModels(node.id);
  return (
    <Card title="Models on this computer" icon="nodes">
      {models.isPending ? (
        <Spinner />
      ) : models.isError ? (
        <p className="error-text">Failed: {friendly(models.error)}</p>
      ) : (
        <Body node={node} data={models.data} />
      )}
    </Card>
  );
}

function Body({ node, data }: { node: NodeInfo; data: NodeModels }) {
  const toast = useToast();
  const queries = useQueryClient();
  const saved = data.default_model?.name ?? "";
  const options = nodeModelOptions(data);
  const savedValue = optionOf(options, saved, data.default_model?.runtime)?.value ?? "";
  const [draft, setDraft] = useState<string | null>(null); // null: as saved
  const selected = draft ?? (data.default_installed ? savedValue : "");
  const [saving, setSaving] = useState(false);
  const missing = data.default_model && !data.default_installed;

  const save = async () => {
    const option = options.find((o) => o.value === selected);
    const program = option && data.runtimes.find((r) => (option.runtime ? r.name === option.runtime : r.models.some((m) => m.name === option.model)));
    const choice = option && program ? { runtime: program.name, name: option.model } : null;
    setSaving(true);
    try {
      await api.setDefaultModel(node.id, choice);
      await queries.invalidateQueries({ queryKey: ["nodes", node.id] });
      setDraft(null);
      toast.show(choice ? `${node.name} now uses ${choice.name} by default` : `Lycosa now picks the model on ${node.name}`);
    } catch (e) {
      toast.show(friendly(e), "error");
    } finally {
      setSaving(false);
    }
  };

  const programs = data.runtimes.filter((r) => r.models.length || r.message).map((r) => (
    <div key={r.name} className="stack-8">
      <p className="small muted">
        {programLabel(r)}
        {r.version ? ` ${r.version}` : ""}
      </p>
      {r.message && (
        <p className="small" style={{ color: "var(--warning-text)", overflowWrap: "anywhere" }}>
          {r.message}
        </p>
      )}
      {r.models.map((m) => (
        <ModelRow key={m.name} model={m} />
      ))}
    </div>
  ));
  if (options.length === 0)
    return (
      <div className="stack-8">
        {programs}
        <p className="muted">No local model found here yet. Install one on this computer, then press Rescan models.</p>
      </div>
    );
  return (
    <div className="stack-8">
      {programs}
      {missing && (
        <p className="small" style={{ color: "var(--warning-text)" }}>
          {saved} is no longer on this computer. Choose another default.
        </p>
      )}
      <div className="row" style={{ alignItems: "flex-end" }}>
        <div className="grow">
          <SelectField
            label="Default model"
            value={selected}
            onChange={setDraft}
            disabled={saving}
            options={[
              { value: "", label: `Automatic${data.used_when_blank && !data.default_installed ? `: ${data.used_when_blank.name}` : ""}` },
              ...options,
            ]}
          />
        </div>
        <Button busy={saving} disabled={!missing && selected === savedValue} aria-label="Save default model" onClick={() => void save()}>
          Save
        </Button>
      </div>
      <p className="small muted">Used when a session on this computer doesn't name a model.</p>
    </div>
  );
}

function ModelRow({ model }: { model: NodeModel }) {
  return (
    <div className="row" data-testid={`installed-${model.name}`} style={{ flexWrap: "wrap", gap: 6 }}>
      <span className="grow mono ellipsis">{model.name}</span>
      {model.size_gb !== null && <Chip small>{model.size_gb} GB</Chip>}
      {model.can_chat === false && <Chip small>can't answer prompts</Chip>}
      {model.can_chat === null && (
        <Chip small title="The program that runs it doesn't say what it can do">
          abilities unknown
        </Chip>
      )}
      {abilities(model).map((a) => (
        <Chip small key={a}>
          {a}
        </Chip>
      ))}
      {model.remote && (
        <Chip small title="Prompts are sent to this model's maker">
          leaves this computer
        </Chip>
      )}
    </div>
  );
}

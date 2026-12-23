import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useNodeModels } from "../../api/queries";
import type { NodeInfo, NodeModel, NodeModels } from "../../api/types";
import { Button, Card, Chip, SelectField, Spinner } from "../../components/ui";
import { useToast } from "../../state/toast";
import { abilities, nodeModelOptions } from "./modelOptions";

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
  const [draft, setDraft] = useState<string | null>(null); // null: as saved
  const selected = draft ?? (data.default_installed ? saved : "");
  const [saving, setSaving] = useState(false);
  const all = data.runtimes.flatMap((r) => r.models.map((m) => ({ runtime: r.name, model: m })));
  const missing = data.default_model && !data.default_installed;

  const save = async () => {
    const choice = all.find((m) => m.model.name === selected);
    setSaving(true);
    try {
      await api.setDefaultModel(node.id, choice ? { runtime: choice.runtime, name: choice.model.name } : null);
      await queries.invalidateQueries({ queryKey: ["nodes", node.id] });
      setDraft(null);
      toast.show(choice ? `${node.name} now uses ${choice.model.name} by default` : `Lycosa now picks the model on ${node.name}`);
    } catch (e) {
      toast.show(friendly(e), "error");
    } finally {
      setSaving(false);
    }
  };

  if (all.length === 0)
    return <p className="muted">No local model found here yet. Install one on this computer, then press Rescan models.</p>;
  return (
    <div className="stack-8">
      {data.runtimes.map((r) => (
        <div key={r.name} className="stack-8">
          <p className="small muted">
            {r.name}
            {r.version ? ` ${r.version}` : ""}
          </p>
          {r.models.map((m) => (
            <ModelRow key={m.name} model={m} />
          ))}
        </div>
      ))}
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
              ...nodeModelOptions(data),
            ]}
          />
        </div>
        <Button busy={saving} disabled={!missing && selected === saved} aria-label="Save default model" onClick={() => void save()}>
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

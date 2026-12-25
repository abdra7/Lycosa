import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useNodeModels } from "../../api/queries";
import type { ModelAbility, NodeInfo, NodeModel, NodeModels } from "../../api/types";
import { Button, Card, Chip, Dialog, SelectField, Spinner } from "../../components/ui";
import { useToast } from "../../state/toast";
import { abilities, FIT_LABEL, nodeModelOptions, optionOf, programLabel } from "./modelOptions";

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
  const [asking, setAsking] = useState<{ runtime: string; model: NodeModel } | null>(null);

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
        <ModelRow key={m.name} model={m} onAbilities={() => setAsking({ runtime: r.name, model: m })} />
      ))}
    </div>
  ));
  const limited = data.limited && <p className="small muted">The owner of this computer lets Lycosa use only some of its models.</p>;
  const dialog = asking && (
    <AbilitiesDialog
      model={asking.model}
      onClose={() => setAsking(null)}
      onSave={async (said) => {
        await api.setModelAbilities(node.id, { runtime: asking.runtime, name: asking.model.name }, said);
        await queries.invalidateQueries({ queryKey: ["nodes", node.id] });
        setAsking(null);
      }}
    />
  );
  if (options.length === 0)
    return (
      <div className="stack-8">
        {programs}
        {limited}
        <p className="muted">
          No local model found here yet. Install one on this computer{node.agent_outdated ? ", then press Rescan models" : ": it appears here within a minute"}.
        </p>
      </div>
    );
  return (
    <div className="stack-8">
      {programs}
      {limited}
      {dialog}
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

const ABILITIES: { value: ModelAbility; label: string; help: string }[] = [
  { value: "completion", label: "Answers prompts", help: "Off for a model that only searches, such as an embedding model." },
  { value: "tools", label: "Uses tools", help: "Off: Lycosa asks it for JSON instead, so it can still be an agent." },
  { value: "vision", label: "Sees pictures", help: "" },
  { value: "thinking", label: "Thinks before it answers", help: "" },
];

/** Its program tells only the model's name. Lycosa never guesses from it. */
function AbilitiesDialog({ model, onClose, onSave }: { model: NodeModel; onClose: () => void; onSave: (abilities: ModelAbility[] | null) => Promise<void> }) {
  const [said, setSaid] = useState<ModelAbility[]>(
    model.set_by_you ? ABILITIES.map((a) => a.value).filter((a) => ({ completion: model.can_chat, tools: model.tools, vision: model.vision, thinking: model.thinking })[a]) : ["completion"],
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async (abilities: ModelAbility[] | null) => {
    setSaving(true);
    setError(null);
    try {
      await onSave(abilities);
    } catch (e) {
      setError(friendly(e));
      setSaving(false);
    }
  };
  return (
    <Dialog
      title={`What can ${model.name} do?`}
      width={460}
      onClose={onClose}
      dismissable={!saving}
      actions={
        <>
          {model.set_by_you && (
            <Button variant="text" disabled={saving} onClick={() => void save(null)}>
              Forget
            </Button>
          )}
          <Button variant="text" disabled={saving} onClick={onClose}>
            Cancel
          </Button>
          <Button busy={saving} onClick={() => void save(said)}>
            Save
          </Button>
        </>
      }
    >
      <div className="stack-12">
        <p className="small muted">The program that runs it doesn't say. Its maker's page does.</p>
        {ABILITIES.map((a) => (
          <div key={a.value}>
            <label className="row small">
              <input
                type="checkbox"
                checked={said.includes(a.value)}
                disabled={saving}
                onChange={(e) => setSaid((before) => (e.target.checked ? [...before, a.value] : before.filter((b) => b !== a.value)))}
              />
              {a.label}
            </label>
            {a.help && <p className="small muted">{a.help}</p>}
          </div>
        ))}
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
      </div>
    </Dialog>
  );
}

function ModelRow({ model, onAbilities }: { model: NodeModel; onAbilities: () => void }) {
  return (
    <div className="row" data-testid={`installed-${model.name}`} style={{ flexWrap: "wrap", gap: 6 }}>
      <span className="grow mono ellipsis">{model.name}</span>
      {model.size_gb !== null && <Chip small>{model.size_gb} GB</Chip>}
      {model.fit && (
        <Chip small title="Estimated from the size of its file and this computer's memory">
          {FIT_LABEL[model.fit]}
        </Chip>
      )}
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
      {model.set_by_you && <Chip small>set by you</Chip>}
      {(model.can_chat === null || model.set_by_you) && !model.remote && (
        <Button variant="text" aria-label={`Set what ${model.name} can do`} onClick={onAbilities}>
          {model.set_by_you ? "Change" : "Set"}
        </Button>
      )}
      {model.remote && (
        <Chip small title="Prompts are sent to this model's maker">
          leaves this computer
        </Chip>
      )}
    </div>
  );
}

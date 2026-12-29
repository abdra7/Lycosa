import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { botApi, type Bot } from "../../api/bots";
import { DEFAULT_CLI_SETTINGS } from "../../api/cli";
import { friendly } from "../../api/errors";
import { displayPath } from "../../api/format";
import { useCollections, useLlmRouting, useNodes } from "../../api/queries";
import { Icon } from "../../components/icons";
import { Button, Dialog, SelectField, Spinner, TextField } from "../../components/ui";
import { AGENT_MODES } from "../tasks/AgentTimeline";
import { SessionSettings } from "../tasks/SessionSettings";
import { asSession, mayDo, modelText, nameOf, usualModel, type ModelChoice } from "./look";
import { MAX_INSTRUCTIONS, tooLong } from "./text";
import type { BotTemplate } from "./templates";
import { BOTS } from "./useBots";
import { useWebSearch, WHERE } from "./useWebSearch";

/** A new bot, from nothing or from a template: a name, what it should do and a
 * model. It starts without tools, until the user gives it some. */
export function NewBotDialog({ template, bots, onClose, onCreated }: { template: BotTemplate | null; bots: Bot[]; onClose: () => void; onCreated: (id: string) => void }) {
  const queries = useQueryClient();
  const routing = useLlmRouting();
  const nodes = useNodes();
  const [name, setName] = useState(() => freeName(template?.name ?? "", bots));
  const [instructions, setInstructions] = useState(template?.instructions ?? "");
  const [collection, setCollection] = useState<string | null>(null);
  // what the settings window saved; until then the usual model
  const [chosen, setChosen] = useState<ModelChoice | null>(null);
  const [choosing, setChoosing] = useState(false);
  const loading = routing.isPending || nodes.isPending;
  const model = chosen ?? usualModel(routing.data, bots, nodes.data ?? []);
  const settings = model && { ...model.settings, knowledge_collection: collection ?? model.settings.knowledge_collection };
  const wantsFolder = !!template?.needs.includes("folder");
  const web = useWebSearch(model?.settings.agent.node_id ?? null);

  const create = useMutation({
    mutationFn: () => botApi.create({ name: name.trim(), instructions: instructions.trim(), description: template?.description ?? "", icon: template?.icon ?? "bot", color: template?.color ?? null, settings: settings!, node_id: model!.node_id }),
    onSuccess: async (bot) => { await queries.invalidateQueries({ queryKey: BOTS }); onCreated(bot.id); },
  });
  const ready = !!name.trim() && !!model && !tooLong(instructions, MAX_INSTRUCTIONS) && !create.isPending;
  const go = () => { if (ready) create.mutate(); };

  if (choosing) {
    const start = model ?? { settings: DEFAULT_CLI_SETTINGS, node_id: null };
    // a template that needs a folder starts the choice in its own mode
    const agent = wantsFolder && !chosen ? { ...start.settings.agent, mode: template!.mode } : start.settings.agent;
    return <SessionSettings bot ownModels session={asSession({ name: name.trim() || "New bot", node_id: start.node_id, settings: { ...start.settings, agent, knowledge_collection: settings?.knowledge_collection ?? null } })} onClose={() => setChoosing(false)}
      onSave={async (changes) => { setChosen({ settings: changes.settings, node_id: changes.node_id }); setCollection(changes.settings.knowledge_collection); setChoosing(false); }} />;
  }

  const mode = model?.settings.agent.mode ?? "chat";
  const folder = mode === "chat" ? null : model!.settings.agent.workspace;
  return (
    <Dialog title="New Bot" width={560} onClose={onClose} dismissable={!create.isPending} actions={<><Button variant="text" disabled={create.isPending} onClick={onClose}>Cancel</Button><Button busy={create.isPending} disabled={!ready} onClick={go}>Create Bot</Button></>}>
      <form className="stack-12" onSubmit={(e) => { e.preventDefault(); go(); }}>
        <TextField label="Name" value={name} onChange={setName} maxLength={60} autoFocus placeholder="e.g. Support Assistant" />
        <TextField label="What should this bot do?" value={instructions} onChange={setInstructions} multiline rows={template ? 7 : 4} placeholder="e.g. Answer questions about our products. Be friendly and short." help="Its model reads this with every message. You can change it at any time."
          error={tooLong(instructions, MAX_INSTRUCTIONS)} />
        <div className="bots-row">
          <Icon name="memory" size={18} />
          <div className="grow"><p className="small muted">Model</p>{loading ? <Spinner small /> : model ? <p className="bots-value">{modelText(model, nodes.data)}</p> : <><p>No model yet</p><p className="small muted">Choose one, or connect a provider under Settings → Providers first.</p></>}</div>
          <Button variant="outlined" disabled={loading} aria-label={model ? "Change the model" : "Choose a model"} onClick={() => setChoosing(true)}>{model ? "Change" : "Choose"}</Button>
        </div>
        {template?.needs.includes("collection") && <Collection value={settings?.knowledge_collection ?? ""} onChange={(v) => setCollection(v)} />}
        {wantsFolder && (
          <div className="bots-row">
            <Icon name="folder" size={18} />
            <div className="grow"><p className="small muted">Computer and folder</p>
              {folder ? <p className="bots-value">{displayPath(folder)} on {nameOf(nodes.data, model!.settings.agent.node_id)}</p> : <p>Not chosen yet</p>}
              {!folder && <p className="small muted">Until you choose a folder, the bot starts in Chat: it can only talk.</p>}
            </div>
            <Button variant="outlined" disabled={loading} aria-label={folder ? "Change the folder" : "Choose a folder"} onClick={() => setChoosing(true)}>{folder ? "Change" : "Choose"}</Button>
          </div>
        )}
        {template?.needs.includes("web") && !web.loading && (
          <div className="bots-row">
            <Icon name="globe" size={18} />
            <div className="grow"><p className="small muted">Web search</p>
              {web.on ? <p>On. The bot asks you before each search.</p> : <><p>Off</p><p className="small muted">Until you turn it on, the bot uses only your files and its model, and says so. You find it under {WHERE}.</p></>}
            </div>
            {!web.on && web.turnOn && <Button variant="outlined" aria-label="Turn on web search" onClick={web.turnOn}>Turn on</Button>}
          </div>
        )}
        {template?.note && <p className="small muted">{template.note}</p>}
        <details className="expander">
          <summary><Icon name="shield" size={18} /><span className="grow">Tools and permissions</span><span className="small muted">{AGENT_MODES.find((m) => m.value === mode)?.label}</span></summary>
          <div className="expander-body stack-8">
            {mayDo(settings ?? DEFAULT_CLI_SETTINGS, web.on, web.browser).map((line) => <p key={line} className="small">{line}</p>)}
            <Button variant="outlined" icon="settings" disabled={loading} onClick={() => setChoosing(true)}>Change tools and permissions</Button>
          </div>
        </details>
        {create.isError && <p className="error-text" role="alert">{friendly(create.error)}</p>}
        <button type="submit" hidden aria-hidden="true" tabIndex={-1} />
      </form>
    </Dialog>
  );
}

function Collection({ value, onChange }: { value: string; onChange: (name: string) => void }) {
  const collections = useCollections();
  const all = collections.data ?? [];
  return <SelectField label="Collection in Knowledge" value={value} onChange={onChange} disabled={!all.length} options={[{ value: "", label: all.length ? "None" : collections.isPending ? "Loading…" : "You have none yet" }, ...all.map((c) => ({ value: c.name, label: c.name }))]}
    help={all.length || collections.isPending ? "The bot searches it with each message." : "Add your documents on the Knowledge page first. You can choose the collection later, in the bot's Settings."} />;
}

/** "Research Bot", or "Research Bot 2" when there is one already. */
function freeName(name: string, bots: Bot[]): string {
  const taken = new Set(bots.map((b) => b.name.toLocaleLowerCase()));
  let free = name;
  for (let n = 2; free && taken.has(free.toLocaleLowerCase()); n++) free = `${name} ${n}`;
  return free;
}

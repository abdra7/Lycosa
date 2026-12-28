import { useState } from "react";
import { useMutation } from "@tanstack/react-query";

import { botApi, type Bot, type BotFields } from "../../api/bots";
import { friendly } from "../../api/errors";
import { useCollections, useNodes } from "../../api/queries";
import { Icon } from "../../components/icons";
import { Button, Card, SelectField, TextField } from "../../components/ui";
import { useToast } from "../../state/toast";
import { AGENT_MODES } from "../tasks/AgentTimeline";
import { EFFORT_LABELS, SessionSettings } from "../tasks/SessionSettings";
import { Rules } from "../workflows/board/AgentPanel";
import { ColorPicker } from "../workflows/board/color";
import { asSession, BOT_ICONS, botIcon, mayDo, modelText } from "./look";
import { MAX_DESCRIPTION, MAX_INSTRUCTIONS, tooLong } from "./text";
import { BROWSER_WHERE, useWebSearch, WHERE } from "./useWebSearch";

/** Everything here counts from the next message on, in open chats too. */
export function BotSettings({ bot, busy, refresh, onDuplicate, onDelete }: { bot: Bot; busy: boolean; refresh: () => Promise<void>; onDuplicate: () => Promise<void>; onDelete: () => Promise<void> }) {
  const toast = useToast();
  const nodes = useNodes();
  const collections = useCollections();
  const [text, setText] = useState({ name: bot.name, description: bot.description, instructions: bot.instructions });
  const [choosing, setChoosing] = useState(false);
  const change = useMutation({ mutationFn: (changes: Partial<BotFields>) => botApi.update(bot.id, changes), onSettled: refresh, onError: (e) => toast.show(friendly(e), "error") });
  const typed = (key: keyof typeof text) => (value: string) => setText((old) => ({ ...old, [key]: value }));
  const changed = Object.fromEntries((Object.keys(text) as (keyof typeof text)[]).filter((k) => text[k].trim() !== bot[k]).map((k) => [k, text[k].trim()]));
  const wrong = !text.name.trim() || !!tooLong(text.description, MAX_DESCRIPTION) || !!tooLong(text.instructions, MAX_INSTRUCTIONS);
  const save = () => { if (Object.keys(changed).length && !wrong) change.mutate(changed, { onSuccess: () => toast.show("Saved. It counts from the next message on.") }); };
  const { settings } = bot;
  const web = useWebSearch(settings.agent.node_id);
  const saved = settings.knowledge_collection;
  const mode = AGENT_MODES.find((m) => m.value === settings.agent.mode);
  const agentId = bot.last_chat?.agent?.session_id;
  return (
    <div className="bots-settings">
      <Card title="About" icon="bot">
        <form className="stack-12" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <TextField label="Name" value={text.name} onChange={typed("name")} maxLength={60} help="The bot knows itself by this name." />
          <div className="field"><label>Icon</label>
            <div className="bots-icons" role="group" aria-label="Icon">{BOT_ICONS.map((i) => <button key={i.value} type="button" title={i.name} aria-label={i.name} aria-pressed={botIcon(bot) === i.value} onClick={() => change.mutate({ icon: i.value })}><Icon name={i.value} size={20} /></button>)}</div>
          </div>
          <div className="field"><label>Color</label><ColorPicker label="Color" value={bot.color} onChange={(color) => change.mutate({ color })} /></div>
          <TextField label="Description" value={text.description} onChange={typed("description")} multiline rows={2} placeholder="One or two sentences for its card." error={tooLong(text.description, MAX_DESCRIPTION)} />
          <TextField label="Instructions" value={text.instructions} onChange={typed("instructions")} multiline rows={10} placeholder="What should this bot do, and how?" error={tooLong(text.instructions, MAX_INSTRUCTIONS)} help={`Its model reads this with every message. ${text.instructions.trim().length} of ${MAX_INSTRUCTIONS} characters.`} />
          <div className="row"><Button type="submit" busy={change.isPending} disabled={!Object.keys(changed).length || wrong}>Save</Button>{Object.keys(changed).length > 0 && <span className="small muted" role="status">Not saved yet</span>}</div>
        </form>
      </Card>
      <div className="stack-12">
        <Card title="Model" icon="memory">
          <dl className="kv"><dt>Model</dt><dd>{modelText(bot, nodes.data)}</dd><dt>Effort</dt><dd>{settings.reasoning_effort ? EFFORT_LABELS[settings.reasoning_effort] : "The model's default"}</dd></dl>
          <Button variant="outlined" icon="settings" onClick={() => setChoosing(true)}>Change model and effort</Button>
        </Card>
        <Card title="Tools and permissions" icon="shield">
          <p><strong>{mode?.label}</strong></p>
          <ul className="bots-may">{mayDo(settings, web.on, web.browser).map((line) => <li key={line}>{line}</li>)}</ul>
          <Button variant="outlined" icon="settings" onClick={() => setChoosing(true)}>Change folder and permissions</Button>
          {!web.loading && (
            <div className="bots-web">
              <p className="small"><strong>Web search:</strong> {web.on ? "on for this computer" : "off"}{web.on && !["agent", "autonomous"].includes(settings.agent.mode) ? `, but not in the mode ${mode?.label}` : ""}</p>
              {!web.on && (web.turnOn ? <button type="button" className="link-button small" onClick={web.turnOn}>Turn it on under {WHERE}</button> : <p className="small muted">Turn it on in the app on that computer, under {WHERE}.</p>)}
              {!web.browser ? <p className="small"><strong>Browser:</strong> off. <span className="muted">You turn it on under {BROWSER_WHERE}.</span></p>
                : <label className="row small"><input type="checkbox" checked={settings.agent.browser !== false} disabled={change.isPending || settings.agent.mode === "chat"} onChange={(e) => change.mutate({ settings: { ...settings, agent: { ...settings.agent, browser: e.target.checked } } })} />Let this bot use the browser of its computer</label>}
            </div>
          )}
          {agentId && settings.agent.mode !== "chat" && <div className="bots-rules"><Rules sessionId={agentId} /></div>}
        </Card>
        <Card title="Knowledge" icon="knowledge">
          <SelectField label="Collection" value={saved ?? ""} disabled={change.isPending} onChange={(value) => change.mutate({ settings: { ...settings, knowledge_collection: value || null } })}
            options={[{ value: "", label: "None" }, ...(collections.data ?? []).map((c) => ({ value: c.name, label: c.name })), ...(saved && !(collections.data ?? []).some((c) => c.name === saved) ? [{ value: saved, label: collections.isPending ? saved : `${saved} (not found)` }] : [])]}
            help="The bot searches it with each message." />
        </Card>
        <Card title="This bot" icon="more">
          <div className="stack-8">
            <p className="small muted">A copy takes the name, texts, look, model and effort. It gets no folder, no tools, no knowledge and no chats.</p>
            <div className="row wrap"><Button variant="outlined" icon="copy" disabled={busy} onClick={() => void onDuplicate()}>Duplicate</Button><Button variant="outlined" icon="delete" className="error-text" disabled={busy} onClick={() => void onDelete()}>Delete…</Button></div>
          </div>
        </Card>
      </div>
      {choosing && <SessionSettings bot ownModels session={asSession(bot)} onClose={() => setChoosing(false)} onSave={async ({ settings: next, node_id }) => { await botApi.update(bot.id, { settings: next, node_id }); await refresh(); setChoosing(false); }} />}
    </div>
  );
}

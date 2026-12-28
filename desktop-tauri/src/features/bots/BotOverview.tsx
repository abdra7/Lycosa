import type { Bot, BotChat } from "../../api/bots";
import { displayPath, localTime } from "../../api/format";
import { useNodes } from "../../api/queries";
import { Button, Card } from "../../components/ui";
import { EFFORT_LABELS } from "../tasks/SessionSettings";
import { mayDo, modelText, nameOf } from "./look";
import { useWebSearch } from "./useWebSearch";

/** What the bot is, what it works with and what it may do. */
export function BotOverview({ bot, chats, onSettings, onOpen }: { bot: Bot; chats: BotChat[]; onSettings: () => void; onOpen: (chat: string) => void }) {
  const nodes = useNodes();
  const { settings } = bot;
  const { mode, node_id, workspace } = settings.agent;
  const tools = mode !== "chat" && workspace;
  const web = useWebSearch(node_id);
  return (
    <div className="bots-facts">
      <Card title="What it does" icon="info" actions={<Button variant="text" onClick={onSettings}>Change</Button>}>
        <p className="bots-text">{bot.instructions || "It has no instructions yet, so it only knows its name."}</p>
      </Card>
      <Card title="What it may do" icon="shield" actions={<Button variant="text" onClick={onSettings}>Change</Button>}>
        <ul className="bots-may">{mayDo(settings, web.on, web.browser).map((line) => <li key={line}>{line}</li>)}</ul>
      </Card>
      <Card title="Works with" icon="memory">
        <dl className="kv">
          <dt>State</dt><dd>{bot.stopped ? "Off: it takes no messages" : "On: it takes messages"}</dd>
          <dt>Model</dt><dd>{modelText(bot, nodes.data)}</dd>
          <dt>Effort</dt><dd>{settings.reasoning_effort ? EFFORT_LABELS[settings.reasoning_effort] : "The model's default"}</dd>
          <dt>Computer</dt><dd>{tools ? nameOf(nodes.data, node_id) : "None"}</dd>
          <dt>Folder</dt><dd>{tools ? displayPath(workspace) : "None"}</dd>
          <dt>Web search</dt><dd>{web.on && tools && mode !== "plan" ? "On" : "Off"}</dd>
          <dt>Browser</dt><dd>{web.browser && tools && settings.agent.browser !== false ? "On" : "Off"}</dd>
          <dt>Knowledge</dt><dd>{settings.knowledge_collection ?? (settings.knowledge_query ? "All collections" : "None")}</dd>
        </dl>
      </Card>
      <Card title="Latest chats" icon="chat">
        {chats.length ? <ul className="bots-latest">{chats.slice(0, 5).map((c) => <li key={c.id}><button type="button" className="link-button ellipsis" title={c.name} onClick={() => onOpen(c.id)}>{c.name}</button><span className="small muted">{c.waiting ? "Waiting for you" : c.working ? "Working" : localTime(c.used_at)}</span></li>)}</ul> : <p className="muted">Nobody has written to this bot yet.</p>}
      </Card>
    </div>
  );
}

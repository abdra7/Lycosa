import type { GroupPage } from "../../../api/botGroups";
import { Icon } from "../../../components/icons";
import { Button, IconButton } from "../../../components/ui";
import { useNav } from "../../../state/nav";
import { colorStyle } from "../../workflows/board/color";
import { botIcon } from "../look";
import { shortTime } from "../../../api/format";
import { feedOf } from "./words";

/** Who is in the group, and what really happened. On a narrow window it opens over the chat. */
export function GroupSide({ page, open, onClose, onAdd }: { page: GroupPage; open: boolean; onClose: () => void; onAdd: () => void }) {
  const nav = useNav();
  const { members } = page.group;
  const feed = feedOf(page);
  const active = members.filter((m) => m.state !== "stopped").length;
  return (
    <aside className={`group-side ${open ? "open" : ""}`} id="group-side" aria-label="Collaborators and activity" onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <div className="row"><h2 className="grow">Collaborators &amp; Roles</h2><span className="group-side-close"><IconButton icon="close" label="Close" onClick={onClose} /></span></div>
      <h3 className="muted">Active Bots ({active})</h3>
      <ul className="group-people">
        {members.map((m) => (
          <li key={m.bot_id}><button type="button" style={colorStyle(m.color)} title={`Open ${m.name}`} onClick={() => nav.push({ kind: "bot", botId: m.bot_id, tab: "overview" })}>
            <span className="wf-avatar"><Icon name={botIcon(m)} size={18} /></span>
            <span className="grow"><strong className="own-direction">{m.name}</strong><span className="muted own-direction">{m.state === "stopped" ? "Switched off" : m.description || "No description yet."}</span></span>
          </button></li>
        ))}
      </ul>
      <Button variant="outlined" icon="add" onClick={onAdd}>Add Bot</Button>
      <hr />
      <h3 className="muted">Activity Feed</h3>
      {feed.length ? (
        <ul className="group-feed">
          {feed.map((d) => <li key={d.key} style={colorStyle(d.bot.color)}><Icon name={botIcon(d.bot)} size={16} /><span className="grow"><bdi>{d.bot.name}</bdi> {d.text}</span><time dateTime={d.at}>{shortTime(d.at)}</time></li>)}
        </ul>
      ) : <p className="small muted">Nothing has happened yet.</p>}
    </aside>
  );
}

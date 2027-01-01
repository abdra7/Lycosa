import type { Group } from "../../../api/botGroups";
import { Icon } from "../../../components/icons";
import { MenuButton } from "../../../components/menu";
import { Button } from "../../../components/ui";
import { TopTitle } from "../../shell/slots";
import { StateChip } from "../../workflows/board/AgentCard";
import { colorStyle } from "../../workflows/board/color";
import { botIcon } from "../look";
import { STATES } from "./words";

/** The group and its bots with what they do now. In the top bar its name opens the list of groups. */
export function GroupHead({ group, groups, works, acting, side, onOpen, onNewGroup, onStop, onInvite, onSide }: {
  group: Group; groups: Group[]; works: boolean; acting: boolean; side: boolean;
  onOpen: (id: string) => void; onNewGroup: () => void; onStop: () => void; onInvite: () => void; onSide: () => void;
}) {
  const count = group.members.length;
  return (
    <header className="group-head">
      <TopTitle><MenuButton className="title-pill" label={`Group chat: ${group.name}`} title="Your groups" groups={[
        // the open group has its newest name; the list is asked less often
        { title: "Your groups", items: [...groups.map((g) => ({ icon: "chat", label: g.id === group.id ? group.name : g.name, chosen: g.id === group.id, run: () => onOpen(g.id) })), { icon: "add", label: "New Group Chat", run: onNewGroup }] },
      ]}><Icon name="chat" size={15} /><strong className="ellipsis"><bdi>{group.name}</bdi></strong><span className="muted">group chat</span><Icon name="chevron" size={13} /></MenuButton></TopTitle>
      <div className="group-title">
        <h2 className="ellipsis own-direction" title={group.name}>{group.name}</h2>
        <span className="muted group-count">{count === 1 ? "1 bot" : `${count} bots`} in this chat</span>
        <span className="spacer" />
        {works && <Button variant="outlined" icon="stop" disabled={acting} title="No other bot answers, and the one at work ends" onClick={onStop}>Stop</Button>}
        <Button variant="outlined" icon="list" className="group-side-button" aria-expanded={side} aria-controls="group-side" onClick={onSide}>Bots and activity</Button>
      </div>
      <ul className="group-pills" aria-label="Bots in this chat">
        {group.members.map((m) => (
          <li key={m.bot_id} className="group-pill" style={colorStyle(m.color)}>
            <Icon name={botIcon(m)} size={16} /><span className="ellipsis own-direction" title={m.name}>{m.name}</span><StateChip state={STATES[m.state]} />
          </li>
        ))}
        <li><Button variant="outlined" icon="add" onClick={onInvite}>Invite Bot</Button></li>
      </ul>
    </header>
  );
}

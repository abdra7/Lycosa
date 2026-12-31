import { useRef, useState, type KeyboardEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import type { Bot } from "../../../api/bots";
import { asParticipants, groupApi, type Group, type GroupFields, type Participant, type RoutingMode } from "../../../api/botGroups";
import { friendly } from "../../../api/errors";
import { useLlmAccounts } from "../../../api/queries";
import type { LlmAccount } from "../../../api/types";
import { Icon } from "../../../components/icons";
import { Button, Dialog, IconButton, SelectField, Spinner, TextField, useConfirm, useOutsideClick } from "../../../components/ui";
import { PROVIDER_LABELS } from "../../tasks/providerLabels";
import { colorStyle } from "../../workflows/board/color";
import { botAbout, botIcon } from "../look";
import { GROUPS, useGroup } from "./useGroup";
import { lastPart } from "./words";

const MIN = 2;
const MAX = 8;
const WHO: { value: RoutingMode; label: string }[] = [
  { value: "fitting", label: "The bots that fit, then the one that sums up" },
  { value: "everyone", label: "Every bot, in this order" },
  { value: "mentions", label: "Nobody: only the ones that I name with @" },
];

interface Seat { bot: Bot; in: boolean; words: string }
const wordsOf = (text: string) => [...new Set(text.split(/[,،;\n]/).map((w) => w.trim()).filter(Boolean))];

/** A new group, or the settings of one. */
export function GroupDialog({ group, bots, onClose, onDone }: { group: string | null; bots: Bot[]; onClose: () => void; onDone: (id: string) => void }) {
  const { page } = useGroup(group);
  if (group && !page.data) return <Dialog title="Group Settings" width={600} onClose={onClose}>{page.isError ? <p className="error-text" role="alert">{friendly(page.error)}</p> : <Spinner />}</Dialog>;
  return <GroupForm group={group ? page.data!.group : null} bots={bots} onClose={onClose} onDone={onDone} />;
}

function GroupForm({ group, bots, onClose, onDone }: { group: Group | null; bots: Bot[]; onClose: () => void; onDone: (id: string) => void }) {
  const queries = useQueryClient();
  const accounts = useLlmAccounts();
  const { confirm, element } = useConfirm();
  const [name, setName] = useState(group?.name ?? "");
  const [seats, setSeats] = useState<Seat[]>(() => {
    const members = group?.members ?? [];
    const seated = members.flatMap((m) => { const bot = bots.find((b) => b.id === m.bot_id); return bot ? [{ bot, in: true, words: m.words.join(", ") }] : []; });
    return [...seated, ...bots.filter((b) => !members.some((m) => m.bot_id === b.id)).map((bot) => ({ bot, in: false, words: "" }))];
  });
  // undefined: not chosen by the user yet, so the last of three or more does it
  const [summer, setSummer] = useState<string | null | undefined>(group ? group.members.find((m) => m.sums_up)?.bot_id ?? null : undefined);
  const [mode, setMode] = useState<RoutingMode>(group?.routing_mode ?? "fitting");
  const [hops, setHops] = useState(String(group?.max_hops ?? 3));
  const [share, setShare] = useState(group?.share_folder_content ?? false);
  const [askEach, setAskEach] = useState(group?.may_ask_each_other ?? false);
  const chosen = seats.filter((s) => s.in);
  const usual = chosen.length > MIN ? chosen[chosen.length - 1]!.bot.id : null;
  const sums = summer === undefined ? usual : chosen.some((s) => s.bot.id === summer) ? summer : null;
  const move = (from: number, by: number) => setSeats((old) => { const next = [...old]; const [seat] = next.splice(from, 1); next.splice(from + by, 0, seat!); return next; });
  const set = (id: string, change: Partial<Seat>) => setSeats((old) => old.map((s) => (s.bot.id === id ? { ...s, ...change } : s)));
  const long = chosen.flatMap((s) => wordsOf(s.words)).some((w) => w.length > 40) || chosen.some((s) => wordsOf(s.words).length > 20);

  const save = useMutation({
    mutationFn: () => {
      const participants: Participant[] = chosen.map((s) => ({ bot_id: s.bot.id, words: wordsOf(s.words), sums_up: s.bot.id === sums }));
      const fields: Partial<GroupFields> & Pick<GroupFields, "name"> = { name: name.trim(), routing_mode: mode, max_hops: Number(hops), share_folder_content: share, ...(group && { may_ask_each_other: askEach }) };
      if (!group) return groupApi.create({ ...fields, participants });
      // while the bots work the seats can't change; what stayed as it was isn't sent
      const same = JSON.stringify(participants) === JSON.stringify(asParticipants(group));
      return groupApi.update(group.id, same ? fields : { ...fields, participants });
    },
    onSuccess: async (page) => { await queries.invalidateQueries({ queryKey: GROUPS }); onDone(page.group.id); },
  });
  const remove = useMutation({ mutationFn: () => groupApi.remove(group!.id), onSuccess: async () => { queries.removeQueries({ queryKey: [...GROUPS, "page", group!.id] }); await queries.invalidateQueries({ queryKey: [...GROUPS, "list"] }); onDone(""); } });
  const busy = save.isPending || remove.isPending;
  const ready = !!name.trim() && chosen.length >= MIN && chosen.length <= MAX && !long && !busy;
  const go = () => { if (ready) save.mutate(); };
  const askRemove = async () => {
    if (await confirm({ title: `Delete ${group!.name}?`, message: "All that was said in this group goes. This can't be undone. The bots stay, and so do files on your computer.", confirmLabel: "Delete group", danger: true })) remove.mutate();
  };
  const problem = save.error ?? remove.error;
  const about = chosen.map((s) => s.bot);
  const folder = folderText(about, accounts.data);
  const locals = new Set(about.map((b) => localModel(b, accounts.data)).filter(Boolean));

  return (
    <Dialog title={group ? "Group Settings" : "New Group Chat"} width={600} onClose={onClose} dismissable={!busy} actions={<>
      {group && <Button variant="text" className="error-text group-remove" disabled={busy} onClick={() => void askRemove()}>Delete group…</Button>}
      <Button variant="text" disabled={busy} onClick={onClose}>Cancel</Button>
      <Button busy={save.isPending} disabled={!ready} onClick={go}>{group ? "Save" : "Create"}</Button>
    </>}>
      <form className="stack-12 group-form" onSubmit={(e) => { e.preventDefault(); go(); }}>
        <TextField label="Name" value={name} onChange={setName} maxLength={60} autoFocus={!group} dir="auto" />
        <div className="field" role="group" aria-label="Bots, in the order in which they answer">
          <span className="group-label">Bots, in the order in which they answer</span>
          <ul className="group-seats">
            {seats.map((s, i) => <SeatRow key={s.bot.id} seat={s} sums={sums === s.bot.id} first={i === 0} last={i === seats.length - 1} onMove={(by) => move(i, by)} onChange={(change) => set(s.bot.id, change)} onSums={(on) => setSummer(on ? s.bot.id : null)} />)}
          </ul>
          {chosen.length < MIN && <p className="small muted">Choose at least {MIN} bots.</p>}
          {chosen.length > MAX && <p className="small error-text">A group takes at most {MAX} bots.</p>}
          {long && <p className="small error-text">A bot takes at most 20 words, each of at most 40 characters.</p>}
        </div>
        <div className="group-two">
          <SelectField label="Without @, who answers?" value={mode} onChange={setMode} options={WHO} />
          <SelectField label="Answers to one message, at most" value={hops} onChange={setHops} options={Array.from({ length: 10 }, (_, n) => ({ value: String(n + 1), label: String(n + 1) }))} />
        </div>
        {mode === "everyone" && chosen.length > Number(hops) && <p className="small muted">{chosen.length} bots answer in turn, but only {hops} {hops === "1" ? "answer" : "answers"} to one message: the others stay silent.</p>}
        {locals.size > 1 && <p className="small muted">These bots use {locals.size} different models on your computer. It loads one after the other, so their answers take longer.</p>}
        {group && (
          <label className="group-share">
            <input type="checkbox" checked={askEach} onChange={(e) => setAskEach(e.target.checked)} />
            <span><strong>Bots may ask each other</strong><span className="muted">A bot that begins a line with @ and a name gives that bot the next turn. These turns count as answers too, so it always ends.</span></span>
          </label>
        )}
        {folder && (
          <label className="group-share">
            <input type="checkbox" checked={share} onChange={(e) => setShare(e.target.checked)} />
            <span><strong>Answers about your folder may go to the other bots’ providers</strong><span className="muted">{folder} Without this, they get only a line that something was left out.</span></span>
          </label>
        )}
        {problem && <p className="error-text" role="alert">{friendly(problem)}</p>}
        <button type="submit" hidden />
      </form>
      {element}
    </Dialog>
  );
}

function SeatRow({ seat, sums, first, last, onMove, onChange, onSums }: { seat: Seat; sums: boolean; first: boolean; last: boolean; onMove: (by: number) => void; onChange: (change: Partial<Seat>) => void; onSums: (on: boolean) => void }) {
  const [menu, setMenu] = useState(false);
  const [words, setWords] = useState(!!seat.words);
  const ref = useOutsideClick<HTMLDivElement>(() => setMenu(false));
  const button = useRef<HTMLSpanElement>(null);
  const { bot } = seat;
  const items = [
    ...(first ? [] : [{ icon: "chevron", up: true, label: "Move up", act: () => onMove(-1) }]),
    ...(last ? [] : [{ icon: "chevron", up: false, label: "Move down", act: () => onMove(1) }]),
    ...(seat.in ? [{ icon: "list", up: false, label: sums ? "Doesn't sum up" : "Sums up at the end", act: () => onSums(!sums) }, { icon: "pen", up: false, label: words ? "Without words" : "Words it answers to…", act: () => { if (words) onChange({ words: "" }); setWords(!words); } }] : []),
  ];
  const close = () => { setMenu(false); button.current?.querySelector("button")?.focus(); };
  const onKey = (e: KeyboardEvent) => {
    if (!menu) return;
    if (e.key === "Escape") { e.stopPropagation(); close(); }
    if (e.key === "Tab") setMenu(false);
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const all = [...ref.current!.querySelectorAll<HTMLElement>('[role="menuitem"]')];
    all[(all.indexOf(document.activeElement as HTMLElement) + step + all.length) % all.length]?.focus();
  };
  return (
    <li className={seat.in ? "in" : ""} style={colorStyle(bot.color)}>
      <div className="group-seat">
        <label><input type="checkbox" checked={seat.in} onChange={(e) => onChange({ in: e.target.checked })} /><span className="wf-avatar small"><Icon name={botIcon(bot)} size={16} /></span><span className="ellipsis own-direction">{bot.name}</span></label>
        {sums && <span className="chip small">sums up at the end</span>}
        <div className="bots-menu" ref={ref} onKeyDown={onKey}>
          <span ref={button}><IconButton icon="more" label={`Order and part of ${bot.name}`} title="More" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)} /></span>
          {menu && <div className="menu" role="menu" aria-label={`Order and part of ${bot.name}`}>{items.map((i, n) => <button key={i.label} type="button" role="menuitem" autoFocus={n === 0} onClick={() => { close(); i.act(); }}><span className={i.up ? "wf-up" : ""}><Icon name={i.icon} size={16} /></span>{i.label}</button>)}</div>}
        </div>
      </div>
      {seat.in && words && <TextField label="Words it answers to" value={seat.words} onChange={(value) => onChange({ words: value })} dir="auto" help="With commas between them. When one of them stands in your message, this bot answers." />}
    </li>
  );
}

/** More bots for a group: one click each. */
export function AddBotDialog({ group, bots, onClose, onAdd }: { group: Group; bots: Bot[]; onClose: () => void; onAdd: (participants: Participant[]) => Promise<void> }) {
  const [busy, setBusy] = useState<string | null>(null);
  const others = bots.filter((b) => !group.members.some((m) => m.bot_id === b.id));
  const full = group.members.length >= MAX;
  const add = async (bot: Bot) => {
    setBusy(bot.id);
    // before the one that sums up, which speaks last
    const now = asParticipants(group);
    const place = now[now.length - 1]?.sums_up ? now.length - 1 : now.length;
    await onAdd([...now.slice(0, place), { bot_id: bot.id, words: [], sums_up: false }, ...now.slice(place)]);
    setBusy(null);
  };
  return (
    <Dialog title="Add a bot" width={480} onClose={onClose} actions={<Button variant="text" onClick={onClose}>Close</Button>}>
      {full ? <p>A group takes at most {MAX} bots.</p> : !others.length ? <p>All your bots are in this group.</p> : (
        <ul className="group-seats">
          {others.map((b) => <li key={b.id} style={colorStyle(b.color)}><div className="group-seat"><span className="wf-avatar small"><Icon name={botIcon(b)} size={16} /></span><span className="grow"><span className="ellipsis own-direction">{b.name}</span><span className="small muted ellipsis own-direction">{botAbout(b) || "No description yet."}</span></span><Button variant="outlined" icon="add" busy={busy === b.id} disabled={!!busy} aria-label={`Add ${b.name}`} onClick={() => void add(b)}>Add</Button></div></li>)}
        </ul>
      )}
    </Dialog>
  );
}

// --- what goes where ------------------------------------------------------------------

const account = (bot: Bot, accounts: LlmAccount[] | undefined) => accounts?.find((a) => a.id === bot.settings.llm_account_id);

/** The provider that gets what this bot is told; null when it stays in the user's network. */
function providerOf(bot: Bot, accounts: LlmAccount[] | undefined): string | null {
  const { llm_account_id, route, provider } = bot.settings;
  if (llm_account_id) { const found = account(bot, accounts); return !found ? "a provider" : found.is_local ? null : found.provider_name; }
  if (route) return ["private", "offline"].includes(route) ? null : `the route “${route}”`;
  return provider === "ollama" ? null : PROVIDER_LABELS[provider] ?? provider;
}

function localModel(bot: Bot, accounts: LlmAccount[] | undefined): string | null {
  return providerOf(bot, accounts) === null && bot.settings.model ? `${bot.settings.model}` : null;
}

const list = (names: string[]) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`);

/** Whose folder, and who would get to know of it. Null: nobody would. */
function folderText(bots: Bot[], accounts: LlmAccount[] | undefined): string | null {
  const inside = bots.filter((b) => b.settings.agent.mode !== "chat" && b.settings.agent.workspace);
  const outside = bots.filter((b) => providerOf(b, accounts) !== null && inside.some((i) => i.id !== b.id));
  if (!inside.length || !outside.length) return null;
  const folders = [...new Set(inside.map((b) => lastPart(b.settings.agent.workspace!)))];
  const by = new Map<string, string[]>();
  for (const b of outside) { const p = providerOf(b, accounts)!; by.set(p, [...(by.get(p) ?? []), b.name]); }
  const uses = [...by].map(([provider, names]) => `${list(names)} ${names.length === 1 ? "uses" : "use"} ${provider}.`);
  return `${list(inside.map((b) => b.name))} ${inside.length === 1 ? "works" : "work"} in the folder${folders.length === 1 ? "" : "s"} ${list(folders)}. ${uses.join(" ")}`;
}

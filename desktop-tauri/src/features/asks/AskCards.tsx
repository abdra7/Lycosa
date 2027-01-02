import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { displayPath } from "../../api/format";
import type { Ask } from "../../api/types";
import { CornerCard } from "../../components/Corner";
import { Button, IconButton } from "../../components/ui";
import { useSeenQuestions } from "../../state/inView";
import { CHAT_KINDS, useNav } from "../../state/nav";
import { useToast } from "../../state/toast";
import { Asked, callText, CHANGES, toolName } from "../tasks/AgentTimeline";
import { fieldsOf, ruleName } from "../tasks/browserWords";
import { PRINCE } from "../voice/settings";
import { useVoice } from "../voice/useVoice";
import { askId, ASKS, useNow } from "./useAsks";

type Payload = Record<string, unknown>;
const argsOf = (p: Payload) => (p["arguments"] ?? {}) as Payload;
const KINDS = { session: "session", bot: "bot", agent: "workflow", group: "group chat", voice: "voice assistant" };
const iconOf = (kind: Ask["kind"]) => (kind === "voice" ? "microphone" : CHAT_KINDS[kind].icon);

/** Whether all that a yes covers can be read in a small card. A picture never can. */
export function fits(p: Payload): boolean {
  if (p["place"]) return false;
  const texts = p["tool"] === "browser_fill" ? fieldsOf(argsOf(p)).flatMap((f) => [f.name, f.text]) : Object.values(argsOf(p)).map((v) => (typeof v === "string" ? v : JSON.stringify(v)));
  const whole = texts.join("\n");
  return whole.length <= 260 && whole.split("\n").length <= 6;
}

/** Why there is no "Always" for this. Null: its own text says it. */
function whyNot(ask: Ask): string | null {
  const p = ask.event.payload;
  if (ask.kind === "group") return "In a group every action asks, so there is no “Always”.";
  if (p["risk"] === "browser" || p["risk"] === "point") return null;
  return p["tool"] === "run_command" ? "This command always asks, so there is no “Always”." : "A change to files asks every time, so there is no “Always”.";
}

/** The questions of all agents, one at a time, on every page (ADR-093). One that the user sees
 * in its chat has no card. `hidden`: those that he closed; they still wait. */
export function AskCards({ asks, hidden, onHide }: { asks: Ask[]; hidden: ReadonlySet<string>; onHide: (id: string) => void }) {
  const seen = useSeenQuestions();
  const [at, setAt] = useState<string | null>(null);
  const shown = asks.filter((a) => !seen.has(askId(a)) && !hidden.has(askId(a)));
  const place = Math.max(0, shown.findIndex((a) => askId(a) === at));
  const ask = shown[place];
  // each card has its own clock, which starts with it
  return ask ? <AskCard key={askId(ask)} ask={ask} shown={shown} place={place} setAt={setAt} onHide={onHide} /> : null;
}

function AskCard({ ask, shown, place, setAt, onHide }: { ask: Ask; shown: Ask[]; place: number; setAt: (id: string) => void; onHide: (id: string) => void }) {
  const queries = useQueryClient();
  const nav = useNav();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const now = useNow(!!ask.expires_at);
  const id = askId(ask);
  const p = ask.event.payload;
  // a yes that was said to the card before it must not reach this one (useDeeds.ts)
  const card = useRef<HTMLDivElement>(null);
  useEffect(() => { card.current!.dataset["since"] = String(Date.now()); }, []);
  const voice = useVoice();
  const open = () => (ask.kind === "voice" ? voice.show(true) : nav.open({ kind: ask.kind, place_id: ask.place_id, session_id: ask.chat_id }));
  const decide = async (decision: "approve" | "reject", extra?: { remember: boolean }) => {
    setBusy(true);
    try {
      await api.decideAgentApproval(ask.session_id, id, decision, extra);
      queries.setQueryData<Ask[]>(ASKS, (old) => old?.filter((a) => askId(a) !== id));
    } catch (e) { toast.show(friendly(e), "error"); } finally {
      setBusy(false);
      // its chat may be open below, and shows the same question
      for (const key of [ASKS, ["agent"], ["cli"], ["bots"], ["agent-workflows"]]) void queries.invalidateQueries({ queryKey: key });
    }
  };
  const left = ask.expires_at ? Date.parse(ask.expires_at) - now : null;
  const late = left !== null && left <= 0;
  const question = ask.event.kind === "question";
  const whole = question || fits(p);
  const always = (p["suggestions"] as string[] | undefined) ?? [];
  const who = <><b>{ask.kind === "voice" ? PRINCE : ask.who}</b> {question ? "asks you" : "needs your yes"}</>;
  const about = [ask.place, KINDS[ask.kind], late ? "ended" : left === null ? null : `${Math.ceil(left / 60_000)} min left`].filter(Boolean).join(" · ");
  // only while the focus is in the card: in a box to write these keys mean something else
  const onKey = (e: KeyboardEvent) => {
    if (late || question || busy) return;
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && whole) { e.preventDefault(); e.stopPropagation(); void decide("approve"); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); void decide("reject"); }
  };
  const next = shown[place + 1];
  const steps = shown.length > 1 && <span className="corner-steps"><span className="small muted">{place + 1} of {shown.length}</span>
    <IconButton icon="back" label="The question before" data-opens disabled={place === 0} onClick={() => setAt(askId(shown[place - 1]!))} />
    <IconButton icon="next" label="The next question" data-opens disabled={place === shown.length - 1} onClick={() => setAt(askId(shown[place + 1]!))} /></span>;
  return <div ref={card} className={shown.length > 1 ? "corner-stack" : undefined} role="region" aria-label="Waiting for you" onKeyDown={onKey}>
    {/* said once for each, and not again with every minute that passes */}
    <p className="unseen" aria-live="polite">{late ? null : `${ask.who} waits for you: ${question ? String(p["question"]) : CHANGES[String(p["tool"])] ?? toolName(p["tool"])}`}</p>
    <CornerCard icon={iconOf(ask.kind)} who={who} about={about} late={late} onClose={() => onHide(id)}
      actions={<>
        {late ? <Button variant="outlined" onClick={open}>Open the chat</Button>
          : question ? <Button data-opens onClick={open}>Answer</Button>
          : <>
            {whole ? <Button data-answer="yes" disabled={busy} onClick={() => void decide("approve")}>Yes<kbd aria-hidden="true">Ctrl ↵</kbd></Button> : <Button icon="view" onClick={open}>Look at it first</Button>}
            <Button data-answer="no" variant="outlined" disabled={busy} onClick={() => void decide("reject")}>No<kbd aria-hidden="true">Esc</kbd></Button>
            {whole && always.length > 0 && <Button data-answer="always" variant="outlined" disabled={busy} onClick={() => void decide("approve", { remember: true })}>Always for {always.map(ruleName).join(", ")}</Button>}
          </>}
        {steps}
      </>}>
      <div role="link" tabIndex={0} className="corner-what" title="Open this chat" onClick={open} onKeyDown={(e) => { if (e.key === "Enter") open(); }}>
        {late ? <p className="muted">This question ended after 10 minutes. Nothing was done.</p>
          : question ? <p className="own-direction">{String(p["question"])}</p>
          : whole ? <Asked p={p} folder={ask.folder} computer={ask.computer} />
          : <p><strong>{CHANGES[String(p["tool"])] ?? `${toolName(p["tool"])}?`}</strong> <span className="muted">{callText(argsOf(p))}</span></p>}
      </div>
      {!late && !question && <p className="small muted">{[ask.folder && !whole && `in ${displayPath(ask.folder)}${ask.computer ? ` on ${ask.computer}` : ""}.`, always.length === 0 && whyNot(ask)].filter(Boolean).join(" ")}</p>}
    </CornerCard>
    {next && <p className="corner-next small muted ellipsis">{shown.length - place - 1} more waiting · <bdi>{next.who}</bdi></p>}
  </div>;
}

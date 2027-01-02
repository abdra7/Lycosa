// How much of it is used: the memory of a chat's model, and the plan of a subscription.

import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { CliSession } from "../../api/cli";
import { localTime } from "../../api/format";
import { useLlmAccounts } from "../../api/queries";
import { accountIsNodeRun, planWindowLabel } from "../../api/types";
import { Meter } from "../../components/ui";
import { useFloating } from "../../components/useFloating";
import { short } from "./Memory";

const MINUTE = 60_000;
const AROUND = 2 * Math.PI * 8;
const percentOf = (part: number) => `${Math.round(part * 100)}%`;
const look = (part: number) => (part >= 0.9 ? "full" : part >= 0.7 ? "near" : "");

/** What the chat used, and of how much. `room`: null where nobody says how much the model holds. */
function useUsage(chat: Pick<CliSession, "context" | "settings">) {
  const { context, settings } = chat;
  const accounts = useLlmAccounts();
  const account = accounts.data?.find((a) => (settings.llm_account_id ? a.id === settings.llm_account_id : !!context?.provider && a.provider === context.provider && a.usable));
  const models = useQuery({ queryKey: ["llm", "accounts", account?.id, "models"], queryFn: () => api.listLlmAccountModels(account!.id), enabled: !!context?.provider && !!account, staleTime: MINUTE, retry: false });
  const node = context && !context.provider ? context.node : null;
  const local = useQuery({ queryKey: ["nodes", node, "models"], queryFn: () => api.getNodeModels(node!), enabled: !!node, staleTime: MINUTE, retry: false });
  const plan = useQuery({ queryKey: ["llm", "claude-plan"], queryFn: api.listClaudeSubscriptionNodes, enabled: !!account && accountIsNodeRun(account), staleTime: MINUTE, refetchInterval: 2 * MINUTE, retry: false });
  const held = context && (context.provider
    ? models.data?.find((m) => m.id === context.model)?.context_window
    : local.data?.runtimes.flatMap((r) => r.models).find((m) => m.name === context.model)?.context_length);
  return {
    context: context ?? null, room: held || null, account: account ?? null,
    plan: Object.entries(plan.data?.find((n) => n.node_id === account?.node_id)?.plan_usage ?? {}).flatMap(([name, w]) => (typeof w.utilization === "number" ? [{ name: planWindowLabel(name), part: w.utilization, until: w.resets_at ?? null }] : [])),
  };
}

/** A ring with how full the model's memory is, in every chat; where only the plan of the
 * subscription is known, that one. A click says all of it. */
export function UsageRing({ chat }: { chat: Pick<CliSession, "context" | "settings" | "tokens"> }) {
  const { context, room, plan, account } = useUsage(chat);
  const { open, setOpen, place, panel, style, toggle } = useFloating();
  const first = context && room ? { name: "Context", part: Math.min(1, context.used / room) } : plan.length && !context ? plan[0]! : null;
  if (!first && !context) return null;
  const about = context?.estimated ? "≈ " : "";
  const words = first ? percentOf(first.part) : `${about}${short(context!.used)}`;
  const name = first?.name ?? "Context";
  return <span className="menu-button" ref={place}>
    <button type="button" className={`usage-ring ${first ? look(first.part) : ""}`} aria-label={`${name}: ${words} used`} aria-haspopup="dialog" aria-expanded={open} title="What this chat uses" onClick={toggle}>
      <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><circle cx="10" cy="10" r="8" />{first && <circle className="used" cx="10" cy="10" r="8" strokeDasharray={`${AROUND * first.part} ${AROUND}`} transform="rotate(-90 10 10)" />}</svg>
      <b>{words}</b><span>{name}</span>
    </button>
    {open && createPortal(<div ref={panel} className="menu floating usage-more" role="dialog" aria-label="What this chat uses" style={style} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setOpen(false); place.current?.querySelector("button")?.focus(); } }}>
      {context && <section>
        <h3>Context</h3>
        <Meter label="Context used" at={context.used} of={room} near={!!room && context.used >= room * 0.9}>{about}{context.used.toLocaleString("en-US")}{room ? ` of ${room.toLocaleString("en-US")}` : ""} tokens</Meter>
        <p className="small muted">{room ? `What ${context.model} held with its last answer. /clear empties it.` : `Nobody says how much ${context.model} can hold.`}</p>
      </section>}
      {plan.length > 0 && <section>
        <h3>Your plan{account ? ` · ${account.provider_name}` : ""}</h3>
        {plan.map((w) => <Meter key={w.name} label={`${w.name} limit used`} at={Math.round(w.part * 100)} of={100} near={w.part >= 0.9}>{w.name}: {percentOf(w.part)} used{w.until ? ` · new at ${localTime(new Date(w.until * 1000).toISOString())}` : ""}</Meter>)}
      </section>}
      {!!chat.tokens?.total && <section><h3>This chat</h3><p className="small">{chat.tokens.estimated ? "≈ " : ""}{chat.tokens.total.toLocaleString("en-US")} tokens in all its answers{account && !plan.length && account.billing_label ? ` · ${account.billing_label}` : ""}</p></section>}
    </div>, document.body)}
  </span>;
}

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { agentWorkflowApi } from "../../api/agentWorkflows";
import { accountCommands, searchChats, type CliSettings, type ProviderCommand } from "../../api/cli";
import { friendly } from "../../api/errors";
import { heartbeatAge } from "../../api/format";
import { useAccountModels, useLlmAccounts } from "../../api/queries";
import type { Effort, LlmAccount } from "../../api/types";
import { ChoiceMenu, type Choice, type ChoiceGroup, type MenuApi } from "../../components/message/ChoiceMenu";
import { fitting, type Typed } from "../../components/message/typing";
import { useNav } from "../../state/nav";
import { EFFORT_LABELS } from "../tasks/SessionSettings";
import { accountName, useModelGroups, type ModelChoice } from "./models";

/** What can be done in this place. What is missing isn't offered. */
export interface CommandPlace {
  /** The model and how much it thinks. Not in a group: each bot has its own. */
  model?: { settings: CliSettings; node_id: string | null; hint: string };
  onModel?: (model: ModelChoice) => void;
  onEffort?: (effort: Effort | null) => void;
  onProvider?: (account: LlmAccount, command: ProviderCommand) => void;
  onNew?: () => void;
  onClear?: () => void;
  onRoutine?: (workflow: { id: string; name: string }) => void;
  /** Commands of this place alone. */
  more?: { name: string; icon: string; hint: string; act: () => void }[];
}
interface Command { name: string; icon: string; hint: string; act?: () => void; /** It goes on with a list of its own. */ list?: true }

/** The commands after a /: Lycosa's, then those that the provider of this chat really has. */
export function CommandMenu({ typed, api, place }: { typed: Typed; api: MenuApi; place: CommandPlace }) {
  const accounts = useLlmAccounts();
  const account = accounts.data?.find((a) => a.id === place.model?.settings.llm_account_id) ?? null;
  const models = useAccountModels(place.onEffort && account ? account.id : null);
  const levels = models.data?.find((m) => m.id === place.model?.settings.model)?.effort_levels ?? [];
  const own = useQuery({ queryKey: ["llm", "accounts", account?.id, "commands"], queryFn: () => accountCommands(account!.id), enabled: !!account && !!place.onProvider, staleTime: 5 * 60_000, retry: false });

  const lycosa: Command[] = [
    ...(place.more ?? []),
    ...(place.onModel ? [{ name: "model", icon: "memory", hint: place.model!.hint, list: true as const }] : []),
    ...(place.onNew ? [{ name: "new", icon: "add", hint: "A new chat", act: place.onNew }] : []),
    ...(place.onClear ? [{ name: "clear", icon: "broom", hint: "The model forgets this chat. You still see it", act: place.onClear }] : []),
    { name: "search", icon: "search", hint: "Look for words in your chats", list: true },
    ...(place.onRoutine ? [{ name: "routine", icon: "workflows", hint: "Start one of your workflows", list: true as const }] : []),
    { name: "attach", icon: "clip", hint: "Add a picture", act: api.clip },
  ];
  const provider: Command[] = [
    ...(levels.length && place.onEffort ? [{ name: "effort", icon: "gauge", hint: "How much the model thinks", list: true as const }] : []),
    ...(own.data ?? []).map((c) => ({ name: c.name, icon: "usage", hint: c.description, act: () => place.onProvider!(account!, c) })),
  ];
  const known = [...lycosa, ...provider];
  const begins = typed.from === 0;
  const chosen = typed.rest === null ? undefined : known.find((c) => c.name === typed.search);

  if (chosen?.list) {
    const shared = { api, rest: typed.rest!, place };
    if (chosen.name === "model") return <ModelList {...shared} />;
    if (chosen.name === "effort") return <EffortList {...shared} levels={levels} />;
    if (chosen.name === "search") return <SearchList {...shared} />;
    return <RoutineList {...shared} />;
  }
  const choice = (c: Command): Choice => ({
    key: c.name, icon: c.icon, label: `/${c.name}`, hint: c.hint,
    pick: () => { if (c.list) { const text = `/${c.name} `; api.put(text, text.length); } else { api.done(); c.act!(); } },
  });
  const fits = (all: Command[]) => (typed.rest === null ? fitting(typed.search, all, (c) => c.name) : all.filter((c) => c === chosen)).map(choice);
  const groups = [{ title: "Lycosa", choices: fits(lycosa) }, { title: account ? accountName(account) : "", choices: fits(provider) }];
  const none = !groups.some((g) => g.choices.length);
  // in the middle of a sentence a / can be anything
  return <ChoiceMenu api={api} name="Commands" groups={groups} busy={none && begins && own.isFetching}
    note={none && begins && !own.isFetching ? <>There is no command /{typed.search}. To send it as text, put a space before it.</> : undefined} />;
}

interface ListProps { api: MenuApi; rest: string; place: CommandPlace }

/** One list after a command: what fits, or why there is nothing. */
function List({ api, name, groups, busy, empty }: { api: MenuApi; name: string; groups: ChoiceGroup[]; busy: boolean; empty: string }) {
  const none = !groups.some((g) => g.choices.length);
  return <ChoiceMenu api={api} name={name} groups={groups} busy={busy && none} note={none && !busy ? empty : undefined} />;
}

function ModelList({ api, rest, place }: ListProps) {
  const { groups, busy } = useModelGroups(place.model!.settings, place.model!.node_id);
  return <List api={api} name="Models" busy={busy} empty={rest.trim() ? "No model has this name." : "No model is connected yet."} groups={groups.map((g) => ({
    title: g.title,
    choices: fitting(rest, g.models, (m) => `${m.label} ${m.settings.model}`).map((m) => ({ key: m.key, icon: m.now ? "check" : "memory", label: m.label, hint: m.now ? "now" : m.hint, pick: () => { api.done(); place.onModel!(m); } })),
  }))} />;
}

function EffortList({ api, rest, place, levels }: ListProps & { levels: Effort[] }) {
  const now = place.model!.settings.reasoning_effort ?? null;
  const all = [{ value: null, label: "Default" }, ...levels.map((value) => ({ value, label: EFFORT_LABELS[value] }))];
  return <List api={api} name="Effort" busy={false} empty="This model has no such level." groups={[{
    title: "How much the model thinks",
    choices: fitting(rest, all, (l) => l.label).map((l) => ({ key: l.label, icon: l.value === now ? "check" : "gauge", label: l.label, hint: l.value === now ? "now" : undefined, pick: () => { api.done(); place.onEffort!(l.value); } })),
  }]} />;
}

function RoutineList({ api, rest, place }: ListProps) {
  const flows = useQuery({ queryKey: ["agent-workflows", "names"], queryFn: agentWorkflowApi.list, staleTime: 30_000 });
  return <List api={api} name="Workflows" busy={flows.isPending} empty={flows.isError ? friendly(flows.error) : rest.trim() ? "No workflow has this name." : "You have no workflow yet."} groups={[{
    choices: fitting(rest, flows.data ?? [], (f) => f.name).map((f) => ({ key: f.id, icon: "workflows", label: f.name, pick: () => { api.done(); place.onRoutine!(f); } })),
  }]} />;
}

const KINDS = { session: "CLI", bot: "Bot", agent: "Workflow", group: "Group" };

function SearchList({ api, rest }: ListProps) {
  const nav = useNav();
  const words = useLater(rest.trim());
  const enough = words.length > 1;
  const found = useQuery({ queryKey: ["cli", "search", words], queryFn: () => searchChats(words), enabled: enough, staleTime: 10_000, retry: false });
  return <List api={api} name="Messages" busy={enough && found.isPending} empty={found.isError ? friendly(found.error) : enough ? "No message has these words." : "Write at least two letters."} groups={[{
    choices: (found.data ?? []).map((m, i) => ({
      key: `${m.session_id ?? m.place_id} ${m.at} ${i}`, icon: { session: "terminal", bot: "bot", agent: "workflows", group: "chat" }[m.kind],
      label: m.kind === "group" ? m.place : `${m.place} · ${m.chat}`, hint: `${KINDS[m.kind]}, ${heartbeatAge(m.at)}. ${m.mine ? "You: " : ""}${m.text}`, pick: () => { api.done(); nav.open(m); },
    })),
  }]} />;
}

/** Asked when the typing rests for a moment, not with every letter. */
function useLater(text: string) {
  const [later, setLater] = useState(text);
  useEffect(() => { const wait = setTimeout(() => setLater(text), 250); return () => clearTimeout(wait); }, [text]);
  return later;
}

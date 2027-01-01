import { useState, type ReactNode, type SyntheticEvent } from "react";
import { createPortal } from "react-dom";
import { useQueryClient } from "@tanstack/react-query";

import { agentWorkflowApi } from "../../api/agentWorkflows";
import { cliApi, runAccountCommand, usesTools, type CliSession, type CliSettings, type ProviderCommand } from "../../api/cli";
import { friendly } from "../../api/errors";
import type { LlmAccount } from "../../api/types";
import type { MenuApi } from "../../components/message/ChoiceMenu";
import type { Typed } from "../../components/message/typing";
import { Button, Dialog, useConfirm } from "../../components/ui";
import { useToast } from "../../state/toast";
import { RunDialog } from "../workflows/board/dialogs";
import { triggerText } from "../workflows/board/blocks";
import { CommandMenu, type CommandPlace } from "./CommandMenu";
import { ClearDialog } from "./Memory";
import { accountName, type ModelChoice } from "./models";

const stays = (e: SyntheticEvent) => e.stopPropagation();

/** The / of a chat: its menu for the `MessageBox`, and the windows that a command opens.
 * `session` is null in a group of bots. `save`: a new model for this chat. */
export function useCommands({ session, save, refresh, ofBot, inWorkflow, place = {} }: {
  session: CliSession | null;
  save?: (changes: { settings: CliSettings; node_id: string | null }) => Promise<unknown>;
  refresh: () => unknown;
  /** Its model is the bot's, in all chats. */
  ofBot?: boolean;
  inWorkflow?: boolean;
  place?: Pick<CommandPlace, "onNew" | "more"> & { clear?: boolean };
}) {
  const toast = useToast();
  const queries = useQueryClient();
  const { confirm, element } = useConfirm();
  const [routine, setRoutine] = useState<{ id: string; name: string; count: number; text: string } | null>(null);
  const [clearing, setClearing] = useState(false);
  const [said, setSaid] = useState<{ title: string; text: string } | null>(null);
  const attempt = async (what: () => Promise<unknown>, done?: string) => {
    try { await what(); if (done) toast.show(done); } catch (e) { toast.show(friendly(e), "error"); } finally { void refresh(); }
  };

  const onModel = async (model: ModelChoice) => {
    const { settings } = session!;
    const agent = { ...settings.agent };
    const before = settings.llm_account_id === model.settings.llm_account_id && !!settings.llm_account_id && agent.cloud_consent;
    if (usesTools(session!) && model.goes_to && !before) {
      const sure = await confirm({ title: `Use ${model.label}?`, message: `Files the agent reads${agent.workspace ? ` in ${agent.workspace}` : ""}, and pictures of web pages it opens, may be sent to ${model.goes_to}.`, confirmLabel: "Use it" });
      if (!sure) return;
      agent.cloud_consent = true;
    }
    await attempt(() => save!({ settings: { ...settings, ...model.settings, agent }, node_id: model.node_id }), `${model.label} answers from now on`);
  };
  const onRoutine = (flow: { id: string; name: string }) => attempt(async () => {
    const { agents } = await agentWorkflowApi.board(flow.id);
    const all = agents.filter((a) => !a.archived);
    const count = all.filter((a) => !a.block).length;
    if (!count) throw new Error(`${flow.name} has no agents yet.`);
    setRoutine({ ...flow, count, text: triggerText(all) });
  });
  const onProvider = (account: LlmAccount, command: ProviderCommand) => attempt(async () => {
    setSaid({ title: `${accountName(account)} · /${command.name}`, text: (await runAccountCommand(account.id, command.name)).text });
  });

  const { clear, ...own } = place;
  const whole: CommandPlace = {
    ...own, onRoutine: (flow) => void onRoutine(flow),
    ...(session && save ? {
      model: { settings: session.settings, node_id: session.node_id, hint: ofBot ? "Another model for this bot, in all its chats" : "Another model for the next messages" },
      onModel: (model) => void onModel(model),
      onEffort: (effort) => void attempt(() => save({ settings: { ...session.settings, reasoning_effort: effort }, node_id: session.node_id })),
      onProvider: (account, command) => void onProvider(account, command),
    } : {}),
    ...(session && clear ? { onClear: () => setClearing(true) } : {}),
  };
  // over the whole window, and a click in them is none on the card below
  const windows: ReactNode = (element || routine || said || clearing) && createPortal(<div onPointerDown={stays} onMouseDown={stays} onClick={stays} onKeyDown={stays}>
    {element}
    {clearing && <ClearDialog title="Clear what the model remembers?" count={1} chat={ofBot || !inWorkflow} onClose={() => setClearing(false)} onClear={() => attempt(() => cliApi.clear(session!.id))} />}
    {routine && <RunDialog flow={routine.id} count={routine.count} from={null} text={routine.text} title={`Run ${routine.name}`} onClose={() => setRoutine(null)} onRun={async (input) => {
      await agentWorkflowApi.run(routine.id, input, null);
      setRoutine(null);
      toast.show(`${routine.name} works now. You see it on the page Workflows`);
      void queries.invalidateQueries({ queryKey: ["agent-workflows"] });
    }} />}
    {said && <Dialog title={said.title} width={620} onClose={() => setSaid(null)} actions={<Button onClick={() => setSaid(null)} autoFocus>Close</Button>}><p className="said" dir="auto">{said.text}</p></Dialog>}
  </div>, document.body);
  /** For the ModelPicker; null where the chat can't change its model. */
  const model = session && save ? { settings: session.settings, node_id: session.node_id, onModel: whole.onModel!, onEffort: whole.onEffort! } : null;
  return { model, menu: (typed: Typed, api: MenuApi) => (typed.kind === "/" ? <CommandMenu typed={typed} api={api} place={whole} /> : null), windows };
}

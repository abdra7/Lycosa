import { useEffect, useMemo, useRef, useState } from "react";

import { credentialProblemOf, friendly } from "../../api/errors";
import { useAccountModels, useLlmAccounts, useLlmRouting } from "../../api/queries";
import { accountIsActive, accountIsNodeRun, routeFor, type LlmAccount, type LlmModel } from "../../api/types";
import { Answer } from "../../components/Answer";
import { Icon } from "../../components/icons";
import { tokenCount, tokenDetails } from "../../components/tokens";
import { Button, IconButton, Spinner, useCopy } from "../../components/ui";
import { activeProfile, useSession } from "../../state/session";
import { chatStore, isReady, isSending, useChat, type ChatState, type ChatTurn } from "./chatStore";
import { CredentialAction } from "../llm/UpdateKey";

/** The model a chat starts with when nobody chose one. An account's first model
 * can be a paid one, so a free one comes first: a message must not cost money
 * by accident. */
export const startModel = (models: LlmModel[]) =>
  (models.find((m) => m.id === "openrouter/free") ?? models.find((m) => m.id.endsWith(":free")) ?? models[0])!.id;

/** Chat with any connected model, including a Claude plan through a node's
 * Claude Code (ADR-032). Answers stream in through Lycosa's LLM layer; the
 * conversation stays in this app session only. */
export function ChatScreen() {
  const session = useSession();
  const profileId = activeProfile(session.status)?.id ?? null;
  useEffect(() => chatStore.bindProfile(profileId), [profileId]);

  const chat = useChat();
  const accounts = useLlmAccounts();
  const routing = useLlmRouting();
  const ownDefault = ["personal", "deployment"].some((scope) => !!routeFor(routing.data, "default", scope)?.chain.length);
  const usable = (accounts.data ?? []).filter((a) => a.usable && accountIsActive(a));
  const account = usable.find((a) => a.id === chat.accountId);
  const [input, setInput] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const sending = isSending(chat);

  // a sensible target once accounts load: the default route when you set one,
  // else your Claude plan if connected, else your first usable account whose
  // key wasn't rejected
  useEffect(() => {
    if (!accounts.isSuccess || routing.isPending || chat.targetChosen) return;
    if (ownDefault) return void (chat.accountId && chatStore.selectTarget(null, null, true));
    if (chat.accountId && usable.some((a) => a.id === chat.accountId)) return;
    const preferred = usable.find(accountIsNodeRun) ?? usable.find((a) => a.credential_status !== "invalid" && a.credential_status !== "missing");
    if (preferred) chatStore.selectTarget(preferred.id, null, true);
  }, [accounts.isSuccess, routing.isPending, ownDefault, usable, chat.targetChosen, chat.accountId]);

  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [chat.turns]);

  const send = () => {
    if (!input.trim() || sending || !isReady(chat)) return;
    const text = input;
    setInput("");
    void chatStore.send(text);
  };

  return (
    <div className="page col" style={{ height: "100%", gap: 8 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <h1>Chat</h1>
        <span className="spacer" />
        <TargetPicker usable={usable} chat={chat} />
        <IconButton icon="add" label="New chat" disabled={chat.turns.length === 0} onClick={() => chatStore.clear()} />
      </div>
      <p className="small muted">
        {!account
          ? "Answers come from your default route (set it under Providers → Routing & fallback)."
          : accountIsNodeRun(account)
            ? `Runs Claude Code on ${account.node_name ?? "your node"} with your own Claude plan; usage counts toward its limits.`
            : `${account.provider_name} · ${account.label}`}
      </p>
      <ModelsProblem accountId={account?.id ?? null} />
      <div ref={scroller} className="card grow" style={{ overflow: "auto", minHeight: 200 }}>
        {chat.turns.length === 0 ? (
          <div className="fill-center col">
            <span style={{ color: "var(--primary)" }}>
              <Icon name="chat" size={40} />
            </span>
            <p className="muted">
              {usable.length > 0
                ? "Ask anything. Answers stream in from the model you pick."
                : 'Connect a model first: open Providers and connect an account. To use your Claude plan, connect "Claude subscription".'}
            </p>
          </div>
        ) : (
          chat.turns.map((turn, i) => <Bubble key={i} turn={turn} />)
        )}
      </div>
      <div className="row" style={{ alignItems: "flex-end" }}>
        <textarea
          aria-label="Message"
          className="textarea grow"
          rows={2}
          placeholder="Message (Enter to send, Shift+Enter for a new line)"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
        />
        {sending ? (
          <Button variant="outlined" icon="stop" onClick={() => chatStore.stop()}>
            Stop
          </Button>
        ) : (
          <Button icon="send" disabled={!isReady(chat)} onClick={send}>
            Send
          </Button>
        )}
      </div>
    </div>
  );
}

/** Why there is no model to pick, and what fixes it: with a rejected key this
 * is the first call to fail, and nothing can be sent until it is replaced. */
function ModelsProblem({ accountId }: { accountId: string | null }) {
  const models = useAccountModels(accountId);
  if (!accountId || !models.isError) return null;
  const problem = credentialProblemOf(models.error);
  return (
    <div className="banner error" role="alert">
      <Icon name="warning" />
      <span className="grow">Could not list this account's models: {friendly(models.error)}</span>
      {problem ? (
        <CredentialAction problem={problem} />
      ) : (
        <Button variant="text" busy={models.isFetching} onClick={() => void models.refetch()}>
          Retry
        </Button>
      )}
    </div>
  );
}

function TargetPicker({ usable, chat }: { usable: LlmAccount[]; chat: ChatState }) {
  const accountId = usable.some((a) => a.id === chat.accountId) ? chat.accountId : null;
  const models = useAccountModels(accountId);
  const list = useMemo(() => models.data ?? [], [models.data]);
  const sending = isSending(chat);

  // a model is preselected once the account's models load
  useEffect(() => {
    if (accountId && list.length > 0 && !list.some((m) => m.id === chat.model)) {
      chatStore.selectTarget(accountId, startModel(list), !chat.targetChosen);
    }
  }, [accountId, list, chat.model, chat.targetChosen]);

  return (
    <div className="row">
      <select
        className="select"
        aria-label="Chat target"
        style={{ width: "auto", maxWidth: 280 }}
        value={accountId ?? ""}
        disabled={sending}
        onChange={(e) => chatStore.selectTarget(e.target.value || null, null)}
      >
        <option value="">Default route</option>
        {usable.map((a) => (
          <option key={a.id} value={a.id}>
            {a.provider_name} · {a.label}
          </option>
        ))}
      </select>
      {accountId &&
        (models.isPending ? (
          <Spinner small />
        ) : (
          <select
            className="select"
            aria-label="Model"
            style={{ width: "auto", maxWidth: 240 }}
            value={list.some((m) => m.id === chat.model) ? chat.model! : ""}
            disabled={sending}
            onChange={(e) => chatStore.selectTarget(accountId, e.target.value)}
          >
            <option value="" disabled>
              {models.isError ? "Models unavailable" : "Model"}
            </option>
            {list.map((m) => (
              <option key={m.id} value={m.id}>
                {m.display_name ?? m.id}
              </option>
            ))}
          </select>
        ))}
    </div>
  );
}

function Bubble({ turn }: { turn: ChatTurn }) {
  const copy = useCopy();
  const mine = turn.role === "user";
  const { model, tokens } = turn;
  return (
    <div className={`bubble ${turn.error ? "failed" : mine ? "user" : "assistant"}`}>
      {mine ? <div className="own-direction">{turn.text}</div> : (turn.text || turn.streaming) && <Answer text={turn.text} streaming={turn.streaming} />}
      {turn.error && (
        <div className="row">
          <Icon name="warning" size={16} />
          <span>{turn.error}</span>
        </div>
      )}
      {turn.error && turn.problem && (
        <div className="row">
          <CredentialAction problem={turn.problem} />
        </div>
      )}
      {!mine && !turn.streaming && !turn.error && (
        <div className="row small muted">
          {(model || tokens) && <span title={tokens ? tokenDetails(tokens) : undefined}>{[model, tokens && `${tokenCount(tokens.total, tokens.estimated)} tokens`].filter(Boolean).join(" · ")}</span>}
          <IconButton icon="copy" label="Copy" onClick={() => copy(turn.text)} />
        </div>
      )}
    </div>
  );
}

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { EMPTY, type Message } from "../../api/attachments";
import { botApi, type Bot } from "../../api/bots";
import { cliApi } from "../../api/cli";
import { friendly, isUnreachable } from "../../api/errors";
import { unless } from "../../components/message/draft";
import { useToast } from "../../state/toast";
import { chatName, NEW } from "./text";
import { BOTS } from "./useBots";

/** The messages on their way, by chat. It belongs to the bot's page, so that
 * another tab or chat can be opened while an answer is being written. */
export function useSending(botId: string, onOpen: (chat: string) => void) {
  const queries = useQueryClient();
  const toast = useToast();
  const [sent, setSent] = useState<Record<string, Message>>({});
  // what was typed and not sent, or came back refused
  const [drafts, setDrafts] = useState<Record<string, Message>>({});
  const put = (chat: string, prompt: Message | null) => setSent(({ [chat]: _, ...rest }) => (prompt === null ? rest : { ...rest, [chat]: prompt }));
  const draft = (chat: string, message: Message) => setDrafts((old) => ({ ...old, [chat]: message }));

  const send = async (bot: Bot, chat: string, prompt: Message) => {
    let id = chat;
    put(chat, prompt);
    draft(chat, EMPTY);
    try {
      if (chat === NEW) {
        id = (await botApi.newChat(botId, chatName(prompt.text))).id;
        put(NEW, null);
        put(id, prompt);
        onOpen(id);
      }
      if (bot.settings.agent.mode === "chat") await cliApi.send(id, prompt);
      else {
        const { agent } = await cliApi.sendToAgent(id, prompt);
        await queries.invalidateQueries({ queryKey: ["agent", "events", agent?.session_id] });
      }
    } catch (e) {
      const maybe = isUnreachable(e); // it can still be working
      toast.show(`${friendly(e)}${maybe ? " It may still be working." : ""}`, "error");
      if (!maybe) {
        const from = chat === NEW ? NEW : id;
        setDrafts((old) => ({ ...old, [from]: unless(old[from] ?? EMPTY, prompt) }));
        if (chat === NEW && id !== NEW) { // a chat that nothing was said in
          await cliApi.deleteSession(id).catch(() => {});
          onOpen(NEW);
        }
      }
    } finally {
      await queries.invalidateQueries({ queryKey: BOTS });
      put(id, null);
      if (id !== chat) put(chat, null);
    }
  };
  return { sent, drafts, draft, send, any: Object.keys(sent).length > 0 };
}
export type Sending = ReturnType<typeof useSending>;

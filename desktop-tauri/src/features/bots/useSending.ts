import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { EMPTY, type Message } from "../../api/attachments";
import { botApi, type Bot } from "../../api/bots";
import { cliApi } from "../../api/cli";
import { friendly, isUnreachable } from "../../api/errors";
import { unless } from "../../components/message/draft";
import { useWriteUnsent } from "../../components/message/unsent";
import { useToast } from "../../state/toast";
import { chatName, NEW } from "./text";
import { BOTS } from "./useBots";

/** Where a message to a bot is typed: in a chat, or in the new one that it will begin. */
export const boxOf = (botId: string, chat: string) => (chat === NEW ? `${botId} ${NEW}` : chat);

/** The messages on their way, by chat. It belongs to the bot's page, so that
 * another tab or chat can be opened while an answer is being written. */
export function useSending(botId: string, onOpen: (chat: string) => void) {
  const queries = useQueryClient();
  const toast = useToast();
  const [sent, setSent] = useState<Record<string, Message>>({});
  const write = useWriteUnsent();
  const put = (chat: string, prompt: Message | null) => setSent(({ [chat]: _, ...rest }) => (prompt === null ? rest : { ...rest, [chat]: prompt }));

  const send = async (bot: Bot, chat: string, prompt: Message) => {
    let id = chat;
    put(chat, prompt);
    write(boxOf(botId, chat), EMPTY);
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
        write(boxOf(botId, chat), (now) => unless(now, prompt));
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
  return { sent, send, any: Object.keys(sent).length > 0 };
}
export type Sending = ReturnType<typeof useSending>;

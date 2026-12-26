import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { botApi, botState, type Bot } from "../../api/bots";
import { friendly } from "../../api/errors";
import { useConfirm } from "../../components/ui";
import { useToast } from "../../state/toast";

export const BOTS = ["bots"];

/** All cards in one request, more often while one of them is at work. */
export const useBots = () =>
  useQuery({
    queryKey: [...BOTS, "list"],
    queryFn: botApi.list,
    refetchInterval: (query) => ((query.state.data ?? []).some((b) => ["running", "approval"].includes(botState(b).key)) ? 3_000 : 10_000),
  });

/** What can be done with a bot. The card and its page do it the same way. */
export function useBotActions() {
  const queries = useQueryClient();
  const toast = useToast();
  const { confirm, element } = useConfirm();
  const [busy, setBusy] = useState<string | null>(null);
  const act = async <T,>(bot: Bot, what: () => Promise<T>): Promise<T | null> => {
    setBusy(bot.id);
    try {
      return await what();
    } catch (e) {
      toast.show(friendly(e), "error");
      return null;
    } finally {
      setBusy(null);
      await queries.invalidateQueries({ queryKey: BOTS });
    }
  };
  return {
    /** The bot that something is being done with. */
    busy,
    /** The question before a bot is deleted: put it on the page. */
    element,
    start: (bot: Bot) => act(bot, () => botApi.start(bot.id)),
    stop: (bot: Bot) => act(bot, () => botApi.stop(bot.id)),
    duplicate: async (bot: Bot) => {
      const copy = await act(bot, () => botApi.duplicate(bot.id));
      if (copy) toast.show(`${copy.name} is ready. It only chats: a folder, tools and knowledge are not copied.`);
      return copy;
    },
    /** True when it is gone. */
    remove: async (bot: Bot) => {
      const chats = bot.chat_count === 1 ? "Its chat goes" : `Its ${bot.chat_count} chats go`;
      const sure = await confirm({ title: `Delete ${bot.name}?`, message: `${bot.chat_count ? `${chats} too. ` : ""}This can't be undone. Files on your computer stay as they are, and so does what it used in the token counts.${bot.chat_count ? "" : " It has no chats yet."}`, confirmLabel: "Delete bot", danger: true });
      if (!sure) return false;
      return !!(await act(bot, async () => { await botApi.remove(bot.id); return true; }));
    },
  };
}
export type BotActions = ReturnType<typeof useBotActions>;

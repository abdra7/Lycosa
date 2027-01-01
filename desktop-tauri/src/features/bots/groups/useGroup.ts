import { useCallback, useState } from "react";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import type { Message } from "../../../api/attachments";
import { groupApi, groupWorks, type GroupPage } from "../../../api/botGroups";
import { friendly } from "../../../api/errors";
import { useToast } from "../../../state/toast";

export const GROUPS = ["bot-groups"];
const pageKey = (id: string | null) => [...GROUPS, "page", id];

/** What was typed and not sent, by group: it stays when another group or bot is opened. */
export const drafts = new Map<string, Message>();

/** When the controller last said that a group changed. */
let told = 0;

/** An event of a group: it holds only the number, so the open group asks for what is new. */
export function groupChanged(queries: QueryClient, groupId: unknown) {
  told = Date.now();
  void queries.invalidateQueries({ queryKey: pageKey(String(groupId)) });
}

/** What is there already, and what came after it. A page that isn't about the newest
 * messages would leave a gap: then only the new one counts. */
export function joined(known: GroupPage | undefined, next: GroupPage): GroupPage {
  if (!known) return next;
  // the one thing that changes in a message which is there already
  const before = known.messages.map((m) => { const plan = m.plan && next.plans[m.message_id]; return plan && JSON.stringify(plan) !== JSON.stringify(m.plan) ? { ...m, plan } : m; });
  const last = before[before.length - 1]?.message_id ?? 0;
  const news = next.messages.filter((m) => m.message_id > last);
  if (news[0] && news[0].message_id !== last + 1) return next;
  return { ...next, messages: [...before, ...news], older: known.messages.length ? known.older : next.older };
}

/** All groups, for the list behind the name. It changes when the user changes it. */
export const useGroups = () => useQuery({ queryKey: [...GROUPS, "list"], queryFn: groupApi.list, refetchInterval: 60_000 });

/** The open group. One request brings all that the page shows; with the controller's events
 * the page asks when one comes, without them every 3 seconds while the bots work. */
export function useGroup(id: string | null) {
  const queries = useQueryClient();
  const toast = useToast();
  const [acting, setActing] = useState(false);
  const page = useQuery({
    queryKey: pageKey(id),
    enabled: !!id,
    queryFn: async () => {
      const known = queries.getQueryData<GroupPage>(pageKey(id));
      const last = known?.messages[known.messages.length - 1]?.message_id;
      const next = await groupApi.page(id!, last === undefined ? {} : { after: last });
      return joined(queries.getQueryData<GroupPage>(pageKey(id)), next); // a message of the user can have come meanwhile
    },
    refetchInterval: ({ state }) => (state.data && groupWorks(state.data.group) ? (Date.now() - told < 10_000 ? 6_000 : 3_000) : 20_000),
  });
  const put = useCallback((next: GroupPage) => {
    queries.setQueryData<GroupPage>(pageKey(next.group.id), (known) => joined(known, next));
  }, [queries]);
  /** Do something with the group. The page shows its answer at once. False: refused. */
  const act = useCallback(async (what: () => Promise<GroupPage | unknown>): Promise<boolean> => {
    setActing(true);
    try {
      const next = await what();
      if (next && typeof next === "object" && "group" in next) put(next as GroupPage);
      return true;
    } catch (e) {
      toast.show(friendly(e), "error");
      return false;
    } finally {
      setActing(false);
      void queries.invalidateQueries({ queryKey: pageKey(id) });
    }
  }, [id, put, queries, toast]);
  const older = async () => {
    const first = page.data?.messages[0]?.message_id;
    if (!first) return;
    try {
      const before = await groupApi.page(id!, { before: first });
      queries.setQueryData<GroupPage>(pageKey(id), (known) => (known && known.messages[0]?.message_id === first ? { ...known, messages: [...before.messages, ...known.messages], older: before.older } : known));
    } catch (e) { toast.show(friendly(e), "error"); }
  };
  return { page, acting, act, put, older };
}

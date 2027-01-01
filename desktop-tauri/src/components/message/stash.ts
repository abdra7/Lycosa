// Drafts that were put aside with Ctrl + S (ADR-089): one list for all chats of this user on
// this controller, on this computer only. It stays when Lycosa is closed.

import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";

import type { Message } from "../../api/attachments";
import { activeProfile, useSession } from "../../state/session";
import { hasContent, named } from "./draft";

export interface Draft { id: string; at: number; message: Message }
export const MAX_STASHED = 20;

// IndexedDB, because twenty long texts don't fit in localStorage. Without it (a test, a
// blocked storage) the list lasts as long as the window
const DB = "lycosa-stash";
const TABLE = "drafts";

function work<T>(mode: IDBTransactionMode, what: (table: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return new Promise((done, failed) => {
    const open = indexedDB.open(DB, 1);
    open.onupgradeneeded = () => open.result.createObjectStore(TABLE);
    open.onerror = () => failed(open.error);
    open.onsuccess = () => {
      const db = open.result;
      const go = db.transaction(TABLE, mode);
      const request = what(go.objectStore(TABLE));
      go.oncomplete = () => { db.close(); done(request.result); };
      go.onabort = go.onerror = () => { db.close(); failed(go.error); };
    };
  });
}
const kept = typeof indexedDB !== "undefined";
const load = async (scope: string): Promise<Draft[]> => (kept ? ((await work("readonly", (t) => t.get(scope))) as Draft[] | undefined) ?? [] : []);
const save = async (scope: string, list: Draft[]) => { if (kept) await work("readwrite", (t) => t.put(list, scope)); };

const NONE: Draft[] = [];
const lists = new Map<string, Draft[]>();
const listeners = new Set<() => void>();
const loading = new Set<string>();

function put(scope: string, list: Draft[]) {
  lists.set(scope, list);
  listeners.forEach((tell) => tell());
}

/** For tests. */
export function forgetStash() { lists.clear(); loading.clear(); listeners.forEach((tell) => tell()); }

export interface Stash {
  /** The newest first. */
  list: Draft[];
  /** False: it is full, or this computer couldn't keep it. Nothing is lost then. */
  add: (message: Message) => Promise<boolean>;
  /** Out of the list, and given back. */
  take: (id: string) => Draft | undefined;
}

export function useStash(): Stash {
  const session = useSession();
  const who = session.status.phase === "ready" ? session.status.principal : null;
  const scope = `${activeProfile(session.status)?.id}:${who?.type}:${who?.id}`;
  const list = useSyncExternalStore(subscribe, () => lists.get(scope) ?? NONE);
  useEffect(() => {
    if (loading.has(scope)) return;
    loading.add(scope);
    load(scope).then((saved) => put(scope, [...(lists.get(scope) ?? []), ...saved])).catch(() => loading.delete(scope));
  }, [scope]);
  const add = useCallback(async (message: Message) => {
    const before = lists.get(scope) ?? NONE;
    if (before.length >= MAX_STASHED) return false;
    const next = [{ id: crypto.randomUUID(), at: Date.now(), message }, ...before];
    put(scope, next);
    try { await save(scope, next); return true; } catch { put(scope, before); return false; }
  }, [scope]);
  const take = useCallback((id: string) => {
    const before = lists.get(scope) ?? NONE;
    const next = before.filter((d) => d.id !== id);
    put(scope, next);
    void save(scope, next).catch(() => {});
    return before.find((d) => d.id === id);
  }, [scope]);
  return useMemo(() => ({ list, add, take }), [list, add, take]);
}

/** Another message into a box. What was in it is put aside first, so that it isn't lost. */
export function useReplace(value: Message, onChange: (message: Message) => void) {
  const stash = useStash();
  return (next: Message) => {
    const now = { text: value.text, pasted: named(value) };
    if (hasContent(now)) void stash.add(now);
    onChange(next);
  };
}

function subscribe(tell: () => void) {
  listeners.add(tell);
  return () => { listeners.delete(tell); };
}

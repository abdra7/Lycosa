// What was typed in a box and not sent, by chat (F-67). It is there again on another page, in
// another chat and after Lycosa was closed, with its pasted texts and pictures. It goes when the
// message is sent.

import { useCallback, useEffect, useSyncExternalStore } from "react";

import { EMPTY, type Message } from "../../api/attachments";
import { hasContent, named } from "./draft";
import { canKeep, useOwner, work } from "./store";

type Next = Message | ((now: Message) => Message);
interface Kept { id: string; at: number; message: Message }

/** More than these, and the oldest goes: a chat that was deleted leaves its text behind. */
const MOST = 100;
const REST_MS = 300;

const texts = new Map<string, Message>();
const listeners = new Set<() => void>();
const loading = new Set<string>();
const later = new Map<string, ReturnType<typeof setTimeout>>();

const tell = () => listeners.forEach((one) => one());
const subscribe = (one: () => void) => { listeners.add(one); return () => { listeners.delete(one); }; };

function save(id: string) {
  clearTimeout(later.get(id));
  later.delete(id);
  const now = texts.get(id) ?? EMPTY;
  const message = { text: now.text, pasted: named(now) };
  if (canKeep()) void work("lycosa-unsent", "readwrite", (t) => (hasContent(message) ? t.put({ id, at: Date.now(), message } satisfies Kept, id) : t.delete(id))).catch(() => { /* it stays as long as the window */ });
}

function put(id: string, next: Next) {
  const now = texts.get(id) ?? EMPTY;
  texts.set(id, typeof next === "function" ? next(now) : next);
  tell();
  clearTimeout(later.get(id));
  later.set(id, setTimeout(() => save(id), REST_MS));
}

// the last letters before the window closes
if (typeof window !== "undefined") window.addEventListener("pagehide", () => [...later.keys()].forEach(save));

async function load(owner: string) {
  if (!canKeep() || loading.has(owner)) return;
  loading.add(owner);
  try {
    const all = await work<Kept[]>("lycosa-unsent", "readonly", (t) => t.getAll(IDBKeyRange.bound(`${owner}|`, `${owner}|\uffff`)));
    all.sort((a, b) => b.at - a.at);
    // what was typed meanwhile is newer
    all.slice(0, MOST).filter((k) => !texts.has(k.id)).forEach((k) => texts.set(k.id, k.message));
    tell();
    for (const old of all.slice(MOST)) await work("lycosa-unsent", "readwrite", (t) => t.delete(old.id));
  } catch { loading.delete(owner); }
}

/** For tests: what a restart forgets. */
export function forgetUnsent() {
  later.forEach((wait) => clearTimeout(wait));
  [later, texts, loading].forEach((all) => all.clear());
  tell();
}

/** The box of one place: a chat, a group or an agent. Two boxes of one place hold the same. */
export function useUnsent(place: string): [Message, (next: Next) => void] {
  const owner = useOwner();
  const id = `${owner}|${place}`;
  useEffect(() => void load(owner), [owner]);
  const message = useSyncExternalStore(subscribe, () => texts.get(id) ?? EMPTY);
  return [message, useCallback((next: Next) => put(id, next), [id])];
}

/** To write into the box of any place, also one that isn't open. */
export function useWriteUnsent(): (place: string, next: Next) => void {
  const owner = useOwner();
  return useCallback((place: string, next: Next) => put(`${owner}|${place}`, next), [owner]);
}

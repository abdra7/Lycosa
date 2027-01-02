// What this computer keeps of messages that weren't sent: drafts put aside (stash.ts), and what
// stands in a box (unsent.ts). IndexedDB, because long texts and pictures don't fit in
// localStorage. Without it (a test, a blocked storage) both last as long as the window.

import { activeProfile, useSession } from "../../state/session";

// two stores of one version each: an older Lycosa still reads the one that it knows
type Store = "lycosa-stash" | "lycosa-unsent";
const TABLE = "drafts";

export const canKeep = () => typeof indexedDB !== "undefined";

export function work<T>(store: Store, mode: IDBTransactionMode, what: (table: IDBObjectStore) => IDBRequest): Promise<T> {
  return new Promise((done, failed) => {
    const open = indexedDB.open(store, 1);
    open.onupgradeneeded = () => open.result.createObjectStore(TABLE);
    open.onerror = () => failed(open.error);
    open.onsuccess = () => {
      const db = open.result;
      const go = db.transaction(TABLE, mode);
      const request = what(go.objectStore(TABLE));
      go.oncomplete = () => { db.close(); done(request.result as T); };
      go.onabort = go.onerror = () => { db.close(); failed(go.error); };
    };
  });
}

/** Whose they are: this user on this controller. */
export function useOwner(): string {
  const session = useSession();
  const who = session.status.phase === "ready" ? session.status.principal : null;
  return `${activeProfile(session.status)?.id}:${who?.type}:${who?.id}`;
}

import { useEffect, useRef } from "react";

import { transport } from "./transport";

/** What the Rust side says on a channel, as long as the component is there. */
export function useListen<T = unknown>(channel: string, take: (payload: T) => void) {
  const handler = useRef(take);
  useEffect(() => { handler.current = take; });
  useEffect(() => {
    let over = false;
    let end: (() => void) | undefined;
    void transport().listen<T>(channel, (payload) => handler.current(payload)).then((fn) => (over ? fn() : (end = fn)));
    return () => { over = true; end?.(); };
  }, [channel]);
}

import { useState } from "react";

import { friendly } from "../../api/errors";
import { transport } from "../../ipc/transport";
import { useToast } from "../../state/toast";

/** Something that the app does on this computer. What goes wrong is said, and the answer is
 * null then. */
export function useRun() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = async <T = unknown>(command: string, args?: Record<string, unknown>): Promise<{ value: T } | null> => {
    setBusy(true);
    try { return { value: await transport().invoke<T>(command, args) }; } catch (e) { toast.show(friendly(e), "error"); return null; } finally { setBusy(false); }
  };
  return { busy, run };
}

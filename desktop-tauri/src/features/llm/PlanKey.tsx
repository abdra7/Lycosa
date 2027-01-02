import { useState } from "react";
import { useMutation } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import type { LlmProvider } from "../../api/types";
import { Banner, Button, TextField } from "../../components/ui";
import { probeMessage } from "./accountText";

/** A plan that has a key and no sign-in (mockup 08): what to know first, the page with the key, and
 * the box for it. The key is tried at once: one that the provider refuses isn't kept. */
export function PlanKey({ provider: p, onPage, onChanged }: { provider: LlmProvider; onPage: (url: string) => void; onChanged: () => void }) {
  const [key, setKey] = useState("");
  const connect = useMutation({
    mutationFn: async () => {
      const account = await api.connectLlmAccount({ provider: p.id, label: p.display_name, scope: "personal", baseUrl: null, apiKey: key.trim() });
      const check = await api.testLlmAccount(account.id);
      if (check.status === "ready") return null;
      const wrongKey = check.status === "unauthorized" && check.credential_rejected !== false;
      if (wrongKey) await api.disconnectLlmAccount(account.id);
      return { wrongKey, says: wrongKey ? `${p.display_name} doesn't take this key. Check that it was copied whole, and that it comes from the page above.` : probeMessage(account, check) };
    },
    onSettled: (fault, failed) => { if (!fault && !failed) setKey(""); if (!fault?.wrongKey) onChanged(); },
  });
  const ready = !!key.trim() && !connect.isPending;
  return <div className="prov-key">
    {p.subscription_note && <Banner kind="warning">{p.subscription_note}{" "}{p.docs_url && <button type="button" className="link-button" onClick={() => onPage(p.docs_url)}>What the provider says</button>}</Banner>}
    <form className="row wrap" onSubmit={(e) => { e.preventDefault(); if (ready) connect.mutate(); }}>
      <div className="grow"><TextField label={`Key of the ${p.display_name}`} type="password" value={key} onChange={setKey} disabled={connect.isPending} autoComplete="off" /></div>
      <Button type="submit" busy={connect.isPending} disabled={!ready}>Connect</Button>
      {p.key_url && <Button variant="text" icon="upright" onClick={() => onPage(p.key_url!)}>Get the key</Button>}
    </form>
    {(connect.data || connect.isError) && <p className="error-text" role="alert">{connect.data?.says ?? friendly(connect.error)}</p>}
  </div>;
}

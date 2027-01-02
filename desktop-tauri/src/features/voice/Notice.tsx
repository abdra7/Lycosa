import { useLlmAccounts, useLlmProviders } from "../../api/queries";
import { Button, Dialog } from "../../components/ui";
import { useVoice } from "./useVoice";

/** Before the first talk with an account: what its provider gets and does with it. */
export function Notice() {
  const voice = useVoice();
  const account = useLlmAccounts().data?.find((a) => a.id === voice.notice);
  const provider = useLlmProviders().data?.find((p) => p.id === account?.provider);
  if (!voice.notice) return null;
  return <Dialog title="Before the first talk" width={500} onClose={voice.refuse} actions={<>
    <Button variant="text" onClick={voice.refuse}>Cancel</Button>
    <Button icon="microphone" onClick={voice.agree}>Start talking</Button>
  </>}>
    <div className="stack-12">
      <p>While a talk runs, what you say goes to {account?.provider_name ?? "the provider of the voice model"}, and with it what the assistant reads for you: files, pages and your screen.</p>
      {provider?.data_notice && <p>{provider.data_notice}</p>}
      <p className="muted">The microphone is open only during a talk, and the spider shows it. Lycosa never saves the sound. The words stay on your controller like a chat, and you can delete them in the settings.</p>
    </div>
  </Dialog>;
}

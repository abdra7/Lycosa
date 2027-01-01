import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { friendly } from "../../api/errors";
import { displayPath } from "../../api/format";
import { voiceApi, type Asks } from "../../api/voice";
import { PageHeader, Tabs } from "../../components/page";
import { SettingsChoice, SettingsGroup, SettingsRow, SettingsSwitch } from "../../components/settings";
import { Banner, Button, IconButton, Spinner, useConfirm } from "../../components/ui";
import { useNav } from "../../state/nav";
import { useStandalone } from "../../state/standalone";
import { useToast } from "../../state/toast";
import { useAgentTalk } from "../tasks/Activity";
import { KEYS, languageName, setVoice, useVoiceSettings } from "./settings";
import { useHere } from "./useHere";
import { useVoiceModels } from "./useModels";
import { CHAT, useVoice, useVoiceChat } from "./useVoice";
import { Level, useVoiceEvents } from "./WordsPanel";

type Tab = "voice" | "computer";
const TABS: { value: Tab; label: string }[] = [{ value: "voice", label: "Voice" }, { value: "computer", label: "On this computer" }];
/** The languages that voice models know best. */
const LANGUAGES = "ar-SA ar-EG ar-AE ar-KW ar-JO ar-MA bn-BD cs-CZ da-DK de-DE el-GR en-US en-GB en-IN es-ES es-MX fa-IR fi-FI fil-PH fr-FR he-IL hi-IN hu-HU id-ID it-IT ja-JP ko-KR ms-MY nb-NO nl-NL pl-PL pt-BR pt-PT ro-RO ru-RU sv-SE sw-KE ta-IN th-TH tr-TR uk-UA ur-PK vi-VN cmn-CN".split(" ");
const SYSTEM = "system";

export function VoiceScreen() {
  const [tab, setTab] = useState<Tab>("voice");
  return <div className="page-middle">
    <PageHeader title="Voice assistant" about="Talking to Prince, the spider in the left bar, and what it may do on this computer." />
    <Tabs label="Voice assistant" tabs={TABS} value={tab} onChange={setTab}>{tab === "voice" ? <VoiceTab /> : <ComputerTab />}</Tabs>
  </div>;
}

function VoiceTab() {
  const settings = useVoiceSettings();
  const nav = useNav();
  const voice = useVoice();
  const { models, chosen, loading, failed, connected } = useVoiceModels();
  const chat = useVoiceChat(true);
  const [taken, setTaken] = useState<string | null>(null);
  const keys = async (on: boolean) => {
    setTaken(null);
    try { await voiceApi.keys(on ? KEYS : null); setVoice({ keys: on }); } catch (e) { setTaken(friendly(e)); setVoice({ keys: false }); }
  };
  const key = (m: { account: { id: string }; id: string }) => `${m.account.id} ${m.id}`;
  return <>
    {!loading && !models.length && <Banner kind="warning">
      <span>{failed ? "Lycosa can't read the models of your Google Gemini account now. Look at it under Providers." : connected ? "Your Google Gemini account has no model that hears and speaks." : "Connect Google Gemini first. A free API key of Google AI Studio is enough; a Google AI Pro subscription is no key."}</span>{" "}
      <button type="button" className="link-button" onClick={() => nav.go("providers")}>Open Providers</button>
    </Banner>}
    <SettingsGroup title="Talk">
      <SettingsRow title="Talk to Prince" help="Click the spider above Settings in the left bar. A talk needs the internet, and Lycosa has to be open.">
        {voice.on ? <Button variant="outlined" icon="stop" onClick={voice.stop}>End the talk</Button> : <Button icon="microphone" disabled={!chosen} onClick={voice.start}>Talk now</Button>}
      </SettingsRow>
      <SettingsSwitch title="Keys in every program" on={settings.keys} onChange={(on) => void keys(on)} help={<>{taken ? <span className="error-text">{taken}. </span> : null}<kbd>Ctrl</kbd> <kbd>Shift</kbd> <kbd>Space</kbd> starts a talk and ends it, also while another program is in front.</>} />
    </SettingsGroup>
    <SettingsGroup title="Voice">
      <SettingsRow title="Voice model" help="It hears and speaks itself. What you say goes to its provider.">
        {loading ? <Spinner small /> : <SettingsChoice label="Voice model" value={chosen ? key(chosen) : ""} disabled={!models.length || voice.on} options={models.length ? models.map((m) => ({ value: key(m), label: new Set(models.map((x) => x.account.id)).size > 1 ? `${m.name} · ${m.account.label}` : m.name })) : [{ value: "", label: "None yet" }]}
          onChange={(value) => { const m = models.find((x) => key(x) === value); if (m) setVoice({ account: m.account.id, model: m.id }); }} />}
      </SettingsRow>
      <SettingsRow title="Its voice"><SettingsChoice label="Its voice" value={settings.voice} disabled={voice.on} options={(chat.data?.voices.length ? chat.data.voices : [settings.voice]).map((v) => ({ value: v, label: v }))} onChange={(v) => setVoice({ voice: v })} /></SettingsRow>
      <SettingsRow title="Languages that you speak" help="It writes your words down better when it knows them. Empty: it listens for every language.">
        <Languages />
      </SettingsRow>
      <SettingsRow wide title="How it speaks" help="In your own words: a dialect, a tone, how long its answers are. Empty: it answers the way you speak.">
        <textarea className="textarea own-direction" rows={3} maxLength={600} aria-label="How it speaks" value={settings.manner} onChange={(e) => setVoice({ manner: e.target.value })} />
      </SettingsRow>
    </SettingsGroup>
    <Sound />
    <Kept session={chat.data?.session_id ?? null} />
    <p className="small muted">It can misunderstand you, so look at what it did. Tried on Windows only until now. A change here counts from the next talk.</p>
  </>;
}

function Languages() {
  const { languages } = useVoiceSettings();
  const more = LANGUAGES.filter((l) => !languages.includes(l)).map((l) => ({ value: l, label: languageName(l) })).sort((a, b) => a.label.localeCompare(b.label));
  return <div className="voice-langs">
    {languages.map((l) => <span key={l} className="voice-lang">{languageName(l)}<IconButton icon="close" label={`Remove ${languageName(l)}`} onClick={() => setVoice({ languages: languages.filter((x) => x !== l) })} /></span>)}
    {languages.length < 6 && <SettingsChoice label="Add a language" value="" options={[{ value: "", label: "Add a language" }, ...more]} onChange={(l) => l && setVoice({ languages: [...languages, l] })} />}
  </div>;
}

function Sound() {
  const settings = useVoiceSettings();
  const voice = useVoice();
  const devices = useQuery({ queryKey: ["voice", "devices"], queryFn: voiceApi.devices, staleTime: 5_000, retry: false });
  const attempt = useMutation({ mutationFn: () => voiceApi.tryMicrophone(settings.microphone) });
  const list = (all: { id: string; name: string }[] | undefined, chosen: string | null) => [
    { value: SYSTEM, label: "As in the system" }, ...(all ?? []).map((d) => ({ value: d.id, label: d.name })),
    ...(chosen && all && !all.some((d) => d.id === chosen) ? [{ value: chosen, label: "Not connected now" }] : []),
  ];
  return <SettingsGroup title="Sound">
    <SettingsRow title="Microphone" help={attempt.isPending ? "Say something. It listens for 8 seconds and keeps nothing." : attempt.isError ? <span className="error-text">{friendly(attempt.error)}</span> : attempt.data === undefined ? "It is open only during a talk." : attempt.data > 0.04 ? "It heard you." : <span className="warning-text">It heard nothing. Choose another one, or look whether it is muted.</span>}>
      <Level level={voice.level} on={attempt.isPending} />
      <Button variant="text" disabled={voice.on || attempt.isPending} onClick={() => attempt.mutate()}>Try it</Button>
      <SettingsChoice label="Microphone" value={settings.microphone ?? SYSTEM} disabled={voice.on} options={list(devices.data?.inputs, settings.microphone)} onChange={(v) => setVoice({ microphone: v === SYSTEM ? null : v })} />
    </SettingsRow>
    <SettingsRow title="Loudspeaker"><SettingsChoice label="Loudspeaker" value={settings.loudspeaker ?? SYSTEM} disabled={voice.on} options={list(devices.data?.outputs, settings.loudspeaker)} onChange={(v) => setVoice({ loudspeaker: v === SYSTEM ? null : v })} /></SettingsRow>
    <SettingsSwitch title="I use a headset" on={settings.headset} disabled={voice.on} onChange={(headset) => setVoice({ headset })} help="Then you can interrupt it by speaking. Without one it would hear itself, so it listens only when it is quiet, and a click on the spider interrupts it." />
  </SettingsGroup>;
}

/** Everything that was said and done, and the way to delete it. */
function Kept({ session }: { session: string | null }) {
  const queries = useQueryClient();
  const toast = useToast();
  const voice = useVoice();
  const { confirm, element } = useConfirm();
  const [open, setOpen] = useState(false);
  const events = useVoiceEvents(open ? session : null);
  const forget = async () => {
    if (!(await confirm({ title: "Delete all talks?", message: "Everything that was said and done in your talks is deleted. What they used stays counted.", confirmLabel: "Delete", danger: true }))) return;
    try { await voiceApi.forget(); await queries.invalidateQueries({ queryKey: CHAT }); setOpen(false); } catch (e) { toast.show(friendly(e), "error"); }
  };
  const rows = useAgentTalk({ session: { agent: session ? { session_id: session, status: "idle" } as never : null }, name: "Prince", events: events.data, disabled: true, act: () => {},
    own: (e) => <p className="own-direction">{String(e.payload["text"])}</p>, said: (e) => <p className="own-direction">{String(e.payload["text"])}</p> });
  const day = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" });
  const begins = (events.data ?? []).filter((e) => e.kind === "talk").map((e) => ({ at: Date.parse(e.created_at), key: `t:${e.seq}`, who: "note" as const, node: <p className="small muted">{day.format(new Date(e.created_at))}</p> }));
  return <SettingsGroup title="What was said and done">
    <SettingsRow title="Your talks" help={session ? "Only the words and the steps, on your controller. The sound is never saved." : "There were none yet."}>
      {session && <><Button variant="text" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"}</Button><Button variant="outlined" disabled={voice.on} onClick={() => void forget()}>Delete…</Button></>}
    </SettingsRow>
    {open && <div className="voice-log voice-all">{events.isPending ? <Spinner small /> : [...begins, ...rows].sort((a, b) => a.at - b.at).map((r) => <div key={r.key} className={`voice-line ${r.who}`}>{r.node}</div>)}</div>}
    {element}
  </SettingsGroup>;
}

const WHEN: { value: Asks; label: string; help: string }[] = [
  { value: "every", label: "Before every change", help: "Also before it opens a program or changes the sound." },
  { value: "risky", label: "Only before deleting, overwriting and commands", help: "And on your screen before something is sent, paid, deleted or installed." },
  { value: "never", label: "Never", help: "What a command did, or what was sent on a website, can't be undone." },
];

function ComputerTab() {
  const settings = useVoiceSettings();
  const nav = useNav();
  const toast = useToast();
  const queries = useQueryClient();
  const { status, info } = useStandalone();
  const here = useHere();
  const { confirm, element } = useConfirm();
  const [busy, setBusy] = useState(false);
  const mayHere = !!info?.standaloneAvailable && info.os === "windows";
  const on = !!status?.computerControl;
  const use = async (wanted: boolean) => {
    setBusy(true);
    try { await voiceApi.useComputer(wanted); } catch (e) { toast.show(friendly(e), "error"); } finally { setBusy(false); }
  };
  // the local node starts anew, and says then what it can do
  useEffect(() => { void queries.invalidateQueries({ queryKey: ["agent", "workspaces"] }); }, [on, queries]);
  const choose = async (asks: Asks) => {
    if (asks === "never" && !(await confirm({ title: "Never ask?", message: "The voice assistant then deletes files, runs commands and sends things without a question, also when it misunderstood you. What a command did, or what was sent on a website, can't be undone. This counts only for the voice assistant.", confirmLabel: "Never ask", danger: true }))) return;
    setVoice({ asks });
  };
  return <>
    {!here.loading && !here.folders.length && <Banner kind="warning"><span>Allow a folder first: without one it can only talk and use Lycosa itself.</span>{" "}<button type="button" className="link-button" onClick={() => nav.go("local")}>Open This computer, Local node</button></Banner>}
    <SettingsGroup title="On this computer">
      <SettingsSwitch title="Use this computer" on={on} disabled={busy || !mayHere} onChange={(wanted) => void use(wanted)}
        help={mayHere ? "Opens programs and websites, changes the sound, looks at your screen when a task needs it, clicks and types. Only the voice assistant gets this, never another agent. It never touches Lycosa's own window or a field for a password." : "Works only on Windows for now, where Lycosa itself runs."} />
      <SettingsRow title="Folder" help="Files and commands work in this folder."><SettingsChoice label="Folder" value={here.folder ?? ""} disabled={!here.folders.length} options={here.folders.length ? here.folders.map((f) => ({ value: f, label: displayPath(f) })) : [{ value: "", label: "None yet" }]} onChange={(folder) => setVoice({ folder })} /></SettingsRow>
      <SettingsRow title="Terminal commands and browser" help={`Commands are ${here.commands ? "on" : "off"}, its own browser is ${here.browser ? "on" : "off"}. Both belong to all agents on this computer.`}><Button variant="text" onClick={() => nav.go("local")}>Change</Button></SettingsRow>
    </SettingsGroup>
    <SettingsGroup title="When it asks">
      <div className="set-row wide"><div className="voice-asks" role="radiogroup" aria-label="When it asks">
        {WHEN.map((w) => <label key={w.value}><input type="radio" name="voice-asks" checked={settings.asks === w.value} onChange={() => void choose(w.value)} /><span>{w.label}<span className="small muted">{w.help}</span></span></label>)}
      </div></div>
    </SettingsGroup>
    <p className="small muted">It asks aloud, and a clear yes by voice is enough. A click on the question works too. Lycosa itself checks your words, never the model.</p>
    {element}
  </>;
}

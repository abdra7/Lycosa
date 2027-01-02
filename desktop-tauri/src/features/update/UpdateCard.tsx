import { Answer } from "../../components/Answer";
import { CornerCard } from "../../components/Corner";
import { Button, Meter } from "../../components/ui";
import { LYCOSA_PAGES, openLycosaPage } from "../../ipc/links";
import { useStandalone } from "../../state/standalone";
import { useUpdate, type Work } from "../../state/update";

const KINDS: [keyof Work, string, string][] = [
  ["agents", "agent", "agents"],
  ["workflows", "workflow", "workflows"],
  ["groups", "group", "groups"],
  ["documents", "document for Knowledge", "documents for Knowledge"],
  ["downloads", "model download", "model downloads"],
];

/** "2 agents and 1 workflow work now." */
export function working(work: Work): string {
  const parts = KINDS.flatMap(([kind, one, many]) => (work[kind] ? [`${work[kind]} ${work[kind] === 1 ? one : many}`] : []));
  const single = parts.length === 1 && parts[0]!.startsWith("1 ");
  return `${parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts[0] ?? "Something"} ${single || !parts.length ? "works" : "work"} now.`;
}

const mb = (bytes: number) => Math.round(bytes / 1_000_000).toLocaleString("en-US");

/** A new version, on every page (ADR-094). Nothing is installed without a click here. */
export function UpdateCard() {
  const { info } = useStandalone();
  const update = useUpdate();
  const { status, fault, work, waiting } = update;
  if (status.phase === "none" || update.hidden) return null;
  const name = `Lycosa ${status.version}`;
  const later = <Button variant="outlined" onClick={update.later}>Later</Button>;
  const card = (who: string, children: React.ReactNode, actions: React.ReactNode) =>
    <div role="region" aria-label="Update"><CornerCard news icon="update" who={<b>{who}</b>} actions={actions} onClose={update.later}>{children}</CornerCard></div>;

  if (status.phase === "installing") return card(`Installing ${name}`, <p>Lycosa closes now and starts again with the new version.</p>, null);
  if (status.phase === "getting") return card(`Getting ${name}`,
    <Meter label="Downloaded" at={status.got} of={status.total}>{status.total ? `${mb(status.got)} of ${mb(status.total)} MB` : `${mb(status.got)} MB`}</Meter>,
    <Button variant="outlined" onClick={update.stop}>Stop</Button>);
  const page = <Button variant={status.byHand ? "filled" : "outlined"} onClick={() => void openLycosaPage(LYCOSA_PAGES.releases)}>Open the page of the new version</Button>;
  const ready = `${name} is ${status.phase === "ready" ? "ready" : "here"}`;
  if (fault) return card(ready, <p role="alert">{fault}</p>, <><Button onClick={() => void update.start()}>Try again</Button>{page}{later}</>);
  if (status.phase === "ready" && work) return card(ready,
    <p>{working(work)} {waiting ? "The update starts when nothing works any more and no message is half written." : "The update closes Lycosa."}</p>,
    <>{!waiting && <Button onClick={update.wait}>When they are done</Button>}{later}</>);
  if (status.phase === "ready" && work === null) return card(ready,
    <p>Lycosa can't see whether something works now. The update closes Lycosa.</p>,
    <><Button onClick={() => void update.install()}>Update now</Button>{later}</>);
  return card(ready, <>
    {status.notes && <div className="corner-what small"><p>What is new:</p><Answer text={status.notes} /></div>}
    <p className="small muted">{status.byHand ? "This Lycosa can't update itself, so you install the new one." : status.phase === "ready" && "The update closes Lycosa."} You have {info?.version}. You can't go back to an older version afterwards.</p>
  </>, <>{status.byHand ? page : <Button icon={status.phase === "found" ? "download" : undefined} onClick={() => void update.start()}>Update now</Button>}{later}</>);
}

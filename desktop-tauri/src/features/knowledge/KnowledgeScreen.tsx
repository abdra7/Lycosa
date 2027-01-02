import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { capitalize, chunksLabel, searchKind } from "../../api/format";
import { useCollections, useDocuments } from "../../api/queries";
import type { CollectionInfo, DocumentInfo, RetrievedChunk, UploadOutcome } from "../../api/types";
import { Icon } from "../../components/icons";
import { MenuButton, type MenuItem } from "../../components/menu";
import { PageHeader, Tabs } from "../../components/page";
import { PanelGroup, PanelHead, PanelRow, PanelSearch } from "../../components/panel";
import { Button, Chip, Dialog, IconButton, Spinner, TextField, useConfirm } from "../../components/ui";
import { useArrival } from "../../state/nav";
import { useToast } from "../../state/toast";
import { fitsWords } from "../settings/pages";
import { SecondPanel, SideCards, useChosen } from "../shell/slots";
import "../../styles/knowledge.css";

const documentsLabel = (n: number) => `${n} document${n === 1 ? "" : "s"}`;

export function KnowledgeScreen() {
  const collections = useCollections();
  const queries = useQueryClient();
  const toast = useToast();
  const { confirm, element } = useConfirm();
  const [chosen, setChosen] = useState<string | null>(null);
  const [find, setFind] = useState("");
  const [creating, setCreating] = useState(false);
  const [describing, setDescribing] = useState<CollectionInfo | null>(null);

  const all = collections.data ?? [];
  // the first one is open until another is chosen, also after the open one is deleted
  const open = all.find((c) => c.id === chosen) ?? all[0];
  const shown = all.filter((c) => fitsWords(find, c.name, c.description ?? ""));
  const chosenNow = useChosen();
  const choose = (id: string) => { setChosen(id); chosenNow(); };
  useArrival("collection", (goal) => setChosen(goal.place_id));

  const remove = async ({ id, name }: CollectionInfo) => {
    const ok = await confirm({
      title: "Delete collection?",
      message: `"${name}" and all its documents and vectors will be permanently deleted. This cannot be undone.`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.deleteCollection(id);
    } catch (e) {
      toast.show(friendly(e), "error");
    } finally {
      void queries.invalidateQueries({ queryKey: ["collections"] });
    }
  };

  const deedsOf = (c: CollectionInfo): MenuItem[] => [
    { icon: "pen", label: "Change the description…", run: () => setDescribing(c) },
    { icon: "delete", label: "Delete…", run: () => void remove(c), danger: true },
  ];

  return (
    <>
      <SecondPanel label="Collections">
        <PanelHead title="Knowledge" about="What your agents can read" />
        <PanelSearch label="Search collections" value={find} onChange={setFind} onEnter={() => { if (shown[0]) { choose(shown[0].id); setFind(""); } }} />
        <Button icon="add" className="panel-new" onClick={() => { setCreating(true); chosenNow(); }}>New collection</Button>
        <nav className="panel-list" aria-label="Collections">
          {shown.length > 0 && <PanelGroup title="Collections">{shown.map((c) => (
            <PanelRow key={c.id} label={c.name} icon="folder" current={c === open} title={[c.name, c.description].filter(Boolean).join(" · ")} description={c.document_count === undefined ? undefined : documentsLabel(c.document_count)} end={c.document_count} onClick={() => choose(c.id)}
              menu={<MenuButton className="panel-more" label={`Actions for ${c.name}`} title="More" groups={[deedsOf(c)]} />} />
          ))}</PanelGroup>}
          {all.length > 0 && !shown.length && <p className="small muted panel-none" role="status">No collection has “{find.trim()}” in its name or description.</p>}
        </nav>
      </SecondPanel>
      {open ? (
        <CollectionDetail key={open.id} collection={open} deeds={deedsOf(open)} />
      ) : (
        <div className="page-middle">
          <PageHeader title="Knowledge" about="What your bots, agents and chats can read." />
          {collections.isPending ? <Spinner /> : collections.isError ? <p className="error-text">Failed: {friendly(collections.error)}</p> : (
            <div className="card empty-card">
              <Icon name="knowledge" size={34} />
              <h2>Give your agents something to read</h2>
              <p className="muted">A collection holds documents about one subject. Bots, agents and chats find what is in them.</p>
              <Button icon="add" onClick={() => setCreating(true)}>
                Make your first collection
              </Button>
            </div>
          )}
        </div>
      )}
      {creating && <CreateCollectionDialog onClose={() => setCreating(false)} onCreated={setChosen} />}
      {describing && <DescriptionDialog collection={describing} onClose={() => setDescribing(null)} />}
      {element}
    </>
  );
}

function CreateCollectionDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (id: string) => void }) {
  const queries = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const create = async () => {
    if (!name.trim()) return;
    try {
      const made = await api.createCollection(name.trim(), description.trim() || null);
      void queries.invalidateQueries({ queryKey: ["collections"] });
      onCreated(made.id);
      onClose();
    } catch (e) {
      setError(friendly(e));
    }
  };
  return (
    <Dialog
      title="New collection"
      onClose={onClose}
      width={420}
      actions={
        <>
          <Button variant="text" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => void create()}>Create</Button>
        </>
      }
    >
      <div className="stack-8">
        <TextField label="Name" value={name} onChange={setName} placeholder="product-docs" autoFocus onEnter={() => void create()} />
        <TextField label="Description (optional)" value={description} onChange={setDescription} />
        {error && <p className="error-text">{error}</p>}
      </div>
    </Dialog>
  );
}

function DescriptionDialog({ collection, onClose }: { collection: CollectionInfo; onClose: () => void }) {
  const queries = useQueryClient();
  const [description, setDescription] = useState(collection.description ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await api.describeCollection(collection.id, description.trim());
      void queries.invalidateQueries({ queryKey: ["collections"] });
      onClose();
    } catch (e) {
      setError(friendly(e));
      setBusy(false);
    }
  };
  return (
    <Dialog
      title={collection.name}
      onClose={onClose}
      width={420}
      actions={
        <>
          <Button variant="text" onClick={onClose}>
            Cancel
          </Button>
          <Button busy={busy} onClick={() => void save()}>
            Save
          </Button>
        </>
      }
    >
      <div className="stack-8">
        <TextField
          label="Description"
          value={description}
          onChange={setDescription}
          maxLength={2000}
          autoFocus
          onEnter={() => void save()}
          help="The name stays: your bots, agents and workflows find the collection by it."
        />
        {error && <p className="error-text">{error}</p>}
      </div>
    </Dialog>
  );
}

/** What can be said about a collection from its documents, and nothing more. */
function status(documents: DocumentInfo[] | undefined, uploading: boolean): { text: string; color: string } | null {
  if (uploading) return { text: "Adding documents…", color: "var(--link)" };
  if (!documents) return null;
  const failed = documents.filter((d) => d.status === "failed").length;
  if (!documents.length) return { text: "Empty", color: "var(--text-2)" };
  if (failed) return { text: `${failed} of ${documents.length} not read`, color: "var(--warning)" };
  if (documents.some((d) => d.status !== "embedded")) return { text: "Reading documents…", color: "var(--link)" };
  return { text: "Ready", color: "var(--success)" };
}

/** What one document became. */
const DOCUMENT: Record<string, { label: string; color: string }> = { embedded: { label: "Ready", color: "var(--success)" }, failed: { label: "Not read", color: "var(--error)" } };
const READING = { label: "Reading…", color: "var(--link)" };
type Tab = "documents" | "try";

function CollectionDetail({ collection, deeds }: { collection: CollectionInfo; deeds: MenuItem[] }) {
  const { id, name, description, embedding_backend } = collection;
  const documents = useDocuments(id);
  const queries = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState<Tab>("documents");
  const [uploading, setUploading] = useState(false);
  const [outcomes, setOutcomes] = useState<UploadOutcome[]>([]);
  // the collections with their numbers, and the documents of this one
  const refresh = () => queries.invalidateQueries({ queryKey: ["collections"] });

  const upload = async () => {
    setUploading(true);
    try {
      const done = await api.uploadDocuments(id);
      if (done) setOutcomes(done); // null: the picker was cancelled
    } catch (e) {
      toast.show(friendly(e), "error");
    } finally {
      // failed documents are recorded with their error, so refresh anyway
      void refresh();
      setUploading(false);
    }
  };

  const state = status(documents.data, uploading);
  const chunks = documents.data?.reduce((sum, d) => sum + d.chunk_count, 0);
  const add: MenuItem = { icon: "upload", label: "Add files…", run: () => void upload(), disabled: uploading };
  return (
    <div className="page-middle">
      <PageHeader title={name} about={[documents.data && documentsLabel(documents.data.length), description].filter(Boolean).join(" · ")} mark={state && <Chip small><span className="dot" style={{ background: state.color }} />{state.text}</Chip>}>
        <IconButton icon="refresh" label="Refresh" busy={documents.isRefetching} onClick={() => void refresh()} />
      </PageHeader>
      <SideCards><section className="side-card" aria-label="This collection">
        <h2><Icon name="knowledge" size={17} /><span className="ellipsis" title={name}>{name}</span></h2>
        <dl>
          {documents.data && <><div><dt>Documents</dt><dd>{documents.data.length}</dd></div><div><dt>Chunks</dt><dd>{chunks}</dd></div></>}
          <div title={embedding_backend === "hashing" ? "Finds passages with the words of the question" : undefined}><dt>Finds by</dt><dd>{capitalize(searchKind(embedding_backend))}</dd></div>
        </dl>
        <h3>Actions</h3>
        {[add, ...deeds].map((i) => <button key={i.label} type="button" className={`side-row${i.danger ? " danger" : ""}`} disabled={i.disabled} onClick={i.run}><Icon name={i.icon} size={16} />{i.label}</button>)}
      </section></SideCards>
      {outcomes.length > 0 && <UploadResults outcomes={outcomes} onDismiss={() => setOutcomes([])} />}
      <Tabs<Tab> label={name} value={tab} onChange={setTab} tabs={[{ value: "documents", label: "Documents" }, { value: "try", label: "Try a question" }]}
        end={<Button variant="outlined" icon="upload" busy={uploading} onClick={() => void upload()}>Add files</Button>}>
        {tab === "try" ? <Playground collection={name} /> : <section className="card kn-card" aria-label="Documents">
          {documents.isPending ? (
            <div className="empty-card"><Spinner /></div>
          ) : documents.isError ? (
            <p className="error-text" style={{ padding: 18 }}>Failed: {friendly(documents.error)}</p>
          ) : documents.data.length === 0 ? (
            <div className="empty-card">
              <Icon name="folder" size={34} />
              <h2>No documents in this collection</h2>
              <p className="muted">PDF, Word, Excel, PowerPoint, OpenDocument, EPUB, HTML, CSV and plain text, up to 20 MB for each file.</p>
              <Button icon="upload" busy={uploading} onClick={() => void upload()}>Choose files</Button>
            </div>
          ) : (
            <ul className="kn-docs">
              {documents.data.map((d) => {
                const { label, color } = DOCUMENT[d.status] ?? READING;
                return (
                  <li key={d.id}>
                    <span className="kn-tile"><Icon name="file" size={17} /></span>
                    <div className="grow">
                      <strong><bdi>{d.filename}</bdi></strong>
                      <div className="small muted">{sizeOf(d.size_bytes)}{d.status === "embedded" ? ` · ${chunksLabel(d.chunk_count)}` : d.error ? ` · ${d.error}` : ""}</div>
                    </div>
                    <Chip small><span className="dot" style={{ background: color }} />{label}</Chip>
                  </li>
                );
              })}
            </ul>
          )}
        </section>}
      </Tabs>
    </div>
  );
}

/** 640 KB, 2.4 MB. */
const sizeOf = (bytes: number) => (bytes < 1_048_576 ? `${(bytes / 1024).toFixed(bytes < 10_240 ? 1 : 0)} KB` : `${(bytes / 1_048_576).toFixed(1)} MB`);

/** What became of the picked files, until dismissed: toasts keep the last four
 * for a few seconds, and a file that never reached the controller (missing, too
 * big) is not in the list below. */
function UploadResults({ outcomes, onDismiss }: { outcomes: UploadOutcome[]; onDismiss: () => void }) {
  const failed = outcomes.filter((o) => o.document?.status !== "embedded");
  const only = outcomes.length === 1 && !failed.length ? outcomes[0]!.document! : null;
  const done = outcomes.length - failed.length;
  return (
    <div className={`banner ${failed.length ? "warning" : ""}`} role={failed.length ? "alert" : "status"}>
      <Icon name={failed.length ? "warning" : "check"} />
      <div className="grow" style={{ minWidth: 0, maxHeight: 140, overflow: "auto" }}>
        <div>{only ? `${only.filename}: embedded as ${chunksLabel(only.chunk_count)}` : `${done} of ${outcomes.length} document${outcomes.length === 1 ? "" : "s"} added`}</div>
        {failed.map((o, i) => (
          <div key={i} className="small">
            <strong>{o.filename}</strong>: {o.document?.error ?? o.error ?? "upload failed"}
          </div>
        ))}
      </div>
      <IconButton icon="close" label="Dismiss upload results" onClick={onDismiss} />
    </div>
  );
}

const HOW_MANY = [5, 10, 20];

function Playground({ collection }: { collection: string }) {
  const [query, setQuery] = useState("");
  const [scoped, setScoped] = useState(true);
  const [most, setMost] = useState(HOW_MANY[0]!);
  const [busy, setBusy] = useState(false);
  const [chunks, setChunks] = useState<RetrievedChunk[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const search = async () => {
    if (!query.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      setChunks(await api.retrieve(query.trim(), scoped ? collection : null, most));
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card kn-try" aria-label="Try a question">
      <p className="muted">See which passages a question finds, before a bot or an agent uses them.</p>
      <div className="kn-find">
        <Icon name="search" size={18} />
        <input
          aria-label="Query"
          placeholder={scoped ? `Ask something about ${collection}…` : "Ask something about all collections…"}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") void search();
          }}
        />
      </div>
      <div className="kn-try-row">
        <label className="checkbox" title="Without the check mark, all collections are searched">
          <input type="checkbox" checked={scoped} onChange={(e) => setScoped(e.target.checked)} />
          Only in {collection}
        </label>
        <div className="row">
          <select className="select" aria-label="Most results" value={most} onChange={(e) => setMost(Number(e.target.value))}>
            {HOW_MANY.map((n) => (
              <option key={n} value={n}>
                Up to {n}
              </option>
            ))}
          </select>
          <Button icon="search" busy={busy} disabled={!query.trim()} onClick={() => void search()}>
            Retrieve
          </Button>
        </div>
      </div>
      {error ? (
        <p className="error-text" role="alert">
          {error}
        </p>
      ) : chunks === null ? (
        <p className="kn-none">The passages appear here.</p>
      ) : chunks.length === 0 ? (
        <p className="kn-none" role="status">
          No results.
        </p>
      ) : (
        <ul className="kn-hits" aria-label="Results">
          {chunks.map((c, i) => (
            <li key={i}>
              <span className="mono" title="How well the passage fits the question">
                {c.score.toFixed(2)}
              </span>
              <div className="grow">
                <div className="kn-text own-direction">{c.text}</div>
                <div className="small muted">
                  {c.collection}/{c.source}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

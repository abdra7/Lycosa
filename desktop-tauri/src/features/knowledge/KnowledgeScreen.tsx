import { useId, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { chunksLabel, searchKind, statusColor } from "../../api/format";
import { useCollections, useDocuments } from "../../api/queries";
import type { CollectionInfo, DocumentInfo, RetrievedChunk, UploadOutcome } from "../../api/types";
import { Icon } from "../../components/icons";
import { Button, Chip, Dialog, IconButton, Spinner, TextField, useConfirm } from "../../components/ui";
import { useToast } from "../../state/toast";
import "../../styles/knowledge.css";

const documentsLabel = (n: number) => `${n} document${n === 1 ? "" : "s"}`;
const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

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
  const words = find.trim().toLowerCase();
  const shown = all.filter((c) => `${c.name} ${c.description ?? ""}`.toLowerCase().includes(words));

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

  return (
    <div className="kn">
      <section className="kn-side" aria-label="Collections">
        <div className="row wrap">
          <h2>Collections</h2>
          <span className="spacer" />
          <Button variant="outlined" icon="add" onClick={() => setCreating(true)}>
            New collection
          </Button>
        </div>
        {all.length > 0 && (
          <div className="kn-find">
            <Icon name="search" size={18} />
            <input type="search" aria-label="Search collections" placeholder="Search collections…" value={find} onChange={(e) => setFind(e.target.value)} />
          </div>
        )}
        {collections.isPending ? (
          <Spinner />
        ) : collections.isError ? (
          <p className="error-text">Failed: {friendly(collections.error)}</p>
        ) : all.length === 0 ? (
          <p className="muted">No collections yet.</p>
        ) : shown.length === 0 ? (
          <p className="muted" role="status">
            No collection has “{find.trim()}” in its name or description.
          </p>
        ) : (
          <ul className="kn-list">
            {shown.map((c) => (
              <li key={c.id} className={`kn-item ${c === open ? "open" : ""}`}>
                <Icon name="folder" />
                <div className="grow">
                  <button type="button" className="kn-open" aria-pressed={c === open} onClick={() => setChosen(c.id)}>
                    {c.name}
                  </button>
                  <div className="kn-about">{[c.description || null, searchKind(c.embedding_backend)].filter(Boolean).join(" · ")}</div>
                  <div className="kn-foot">
                    {c.document_count !== undefined && <Chip small>{documentsLabel(c.document_count)}</Chip>}
                    <span className="spacer" />
                    <IconButton icon="pen" label={`Change the description of ${c.name}`} onClick={() => setDescribing(c)} />
                  </div>
                </div>
                <span className="kn-delete">
                  <IconButton icon="delete" label={`Delete ${c.name}`} onClick={() => void remove(c)} />
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <div className="kn-main">
        {open ? (
          <CollectionDetail key={open.id} collection={open} />
        ) : (
          collections.isSuccess && (
            <div className="kn-empty">
              <span className="kn-tile">
                <Icon name="knowledge" size={28} />
              </span>
              <h2>Give your agents something to read</h2>
              <p className="muted">A collection holds documents about one subject. Bots, agents and chats find what is in them.</p>
              <Button icon="add" onClick={() => setCreating(true)}>
                Make your first collection
              </Button>
            </div>
          )
        )}
      </div>
      {creating && <CreateCollectionDialog onClose={() => setCreating(false)} onCreated={setChosen} />}
      {describing && <DescriptionDialog collection={describing} onClose={() => setDescribing(null)} />}
      {element}
    </div>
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

function CollectionDetail({ collection }: { collection: CollectionInfo }) {
  const { id, name, embedding_backend } = collection;
  const documents = useDocuments(id);
  const queries = useQueryClient();
  const toast = useToast();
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
  return (
    <div className="kn-inner">
      <div className="kn-head">
        <div className="kn-title">
          <h1>{name}</h1>
          <dl className="kn-facts">
            <div title={embedding_backend === "hashing" ? "Finds passages with the words of the question" : undefined}>
              <dt>Type</dt>
              <dd>
                <Chip small>{capital(searchKind(embedding_backend))}</Chip>
              </dd>
            </div>
            {state && (
              <div>
                <dt>Status</dt>
                <dd>
                  <Chip small>
                    <span className="dot" style={{ background: state.color }} />
                    {state.text}
                  </Chip>
                </dd>
              </div>
            )}
          </dl>
        </div>
        <div className="row">
          <Button icon="upload" busy={uploading} onClick={() => void upload()}>
            Upload documents
          </Button>
          <IconButton icon="refresh" label="Refresh" busy={documents.isRefetching} onClick={() => void refresh()} />
        </div>
      </div>
      {outcomes.length > 0 && <UploadResults outcomes={outcomes} onDismiss={() => setOutcomes([])} />}
      <section className="card kn-card" aria-label="Documents">
        {documents.isPending ? (
          <div className="kn-empty">
            <Spinner />
          </div>
        ) : documents.isError ? (
          <p className="error-text" style={{ padding: 18 }}>
            Failed: {friendly(documents.error)}
          </p>
        ) : documents.data.length === 0 ? (
          <div className="kn-empty">
            <span className="kn-tile">
              <Icon name="folder" size={28} />
            </span>
            <h2>No documents in this collection</h2>
            <p className="muted">Upload files, and bots, agents and chats can find what is in them.</p>
            <Button icon="upload" busy={uploading} onClick={() => void upload()}>
              Choose files
            </Button>
            <div className="kn-tip">
              <Icon name="info" size={16} />
              <span>PDF, Word, Excel, PowerPoint, OpenDocument, EPUB, HTML, CSV and plain text, up to 20 MB for each file.</span>
            </div>
          </div>
        ) : (
          <ul className="kn-docs" tabIndex={0}>
            {documents.data.map((d) => (
              <li key={d.id}>
                <span style={{ color: statusColor(d.status) }}>
                  <Icon name={d.status === "embedded" ? "check" : d.status === "failed" ? "warning" : "pause"} />
                </span>
                <div className="grow">
                  <div>{d.filename}</div>
                  <div className="small muted">
                    {d.status === "embedded" ? `${chunksLabel(d.chunk_count)} · ${(d.size_bytes / 1024).toFixed(1)} KB` : (d.error ?? d.status)}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
      <Playground collection={name} />
    </div>
  );
}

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
  const title = useId();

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
    <section className="card kn-card kn-try" aria-labelledby={title}>
      <div className="kn-try-head">
        <span className="kn-tile small">
          <Icon name="search" />
        </span>
        <div>
          <h2 id={title}>Retrieval playground</h2>
          <p className="small muted">See which passages a question finds, before a bot or an agent uses them.</p>
        </div>
      </div>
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

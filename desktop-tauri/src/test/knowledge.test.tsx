import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { signedIn } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const LIST = [
  { id: "c1", name: "docs", description: "Manuals", embedding_backend: "hashing", document_count: 1 },
  { id: "c2", name: "store", description: "Files of the shop", embedding_backend: "fastembed", document_count: 0 },
];
const guide = { id: "d1", filename: "guide.pdf", status: "embedded", chunk_count: 4, size_bytes: 2048 };

const setup = async (documents: Record<string, unknown[]> = { c1: [guide], c2: [] }, list: unknown[] = LIST) => {
  const fake = signedIn()
    .route("GET /api/v1/knowledge/collections", list)
    .route("GET /api/v1/knowledge/collections/:id/documents", (call: { path: string }) => documents[call.path.split("/")[5]!] ?? [])
    .route("PATCH /api/v1/knowledge/collections/:id", LIST[0])
    .route("DELETE /api/v1/knowledge/collections/:id", null)
    .route("POST /api/v1/knowledge/retrieve", { chunks: [] });
  renderApp(fake);
  await openPage("Knowledge");
  return { fake, user: userEvent.setup() };
};
const card = async (name: string) => (await screen.findByRole("button", { name })).closest("li")!;
const fact = (name: string) => screen.getByText(name).nextElementSibling;

describe("the Knowledge page", () => {
  it("opens the first collection, and shows what each one has", async () => {
    await setup();
    expect(await screen.findByRole("heading", { name: "docs" })).toBeInTheDocument();
    expect(await screen.findByText("guide.pdf")).toBeInTheDocument();
    expect(within(await card("docs")).getByText("1 document")).toBeInTheDocument();
    expect(within(await card("store")).getByText("0 documents")).toBeInTheDocument();
    expect(fact("Type")).toHaveTextContent("Keyword search");
    expect(fact("Status")).toHaveTextContent("Ready");
  });

  it("says nothing about a number that an older controller doesn't send", async () => {
    await setup(undefined, [{ id: "c1", name: "docs", embedding_backend: "hashing" }]);
    expect(within(await card("docs")).queryByText(/document/)).not.toBeInTheDocument();
  });

  it("opens a collection with the keyboard, like with the mouse", async () => {
    const { user } = await setup();
    (await screen.findByRole("button", { name: "store" })).focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: "No documents in this collection" })).toBeInTheDocument();
    expect(fact("Type")).toHaveTextContent("Semantic search");
    expect(fact("Status")).toHaveTextContent("Empty");
    expect(screen.getByRole("button", { name: "Choose files" })).toBeEnabled();
  });

  it("names the documents that couldn't be read in the status", async () => {
    await setup({ c1: [guide, { ...guide, id: "d2", filename: "old.doc", status: "failed", error: "Save it as .docx" }] });
    expect(await screen.findByText("Save it as .docx")).toBeInTheDocument();
    expect(fact("Status")).toHaveTextContent("1 of 2 not read");
  });

  it("finds a collection by its name or description", async () => {
    const { user } = await setup();
    const find = await screen.findByLabelText("Search collections");
    await user.type(find, "SHOP");
    expect(screen.getByRole("button", { name: "store" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "docs" })).not.toBeInTheDocument();
    // what is open stays open: a search isn't a choice
    expect(screen.getByRole("heading", { name: "docs" })).toBeInTheDocument();
    await user.clear(find);
    await user.type(find, "nothing like it");
    expect(screen.getByRole("status")).toHaveTextContent("No collection has “nothing like it”");
  });

  it("changes a description, and says why the name stays", async () => {
    const { fake, user } = await setup();
    await user.click(await screen.findByRole("button", { name: "Change the description of docs" }));
    const dialog = screen.getByRole("dialog", { name: "docs" });
    expect(dialog).toHaveTextContent("The name stays");
    const box = within(dialog).getByLabelText("Description");
    expect(box).toHaveValue("Manuals");
    await user.clear(box);
    await user.type(box, "All manuals{Enter}");
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/knowledge/collections/c1")[0]!.body).toEqual({ description: "All manuals" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("asks before it deletes a collection", async () => {
    const { fake, user } = await setup();
    await user.click(await screen.findByRole("button", { name: "Delete store" }));
    expect(fake.apiCall("DELETE", "/api/v1/knowledge/collections/c2")).toHaveLength(0);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(fake.apiCall("DELETE", "/api/v1/knowledge/collections/c2")).toHaveLength(1));
  });

  it("tries a question in all collections, with as many results as chosen", async () => {
    const { fake, user } = await setup();
    const retrieve = await screen.findByRole("button", { name: "Retrieve" });
    expect(retrieve).toBeDisabled();
    expect(screen.getByText("The passages appear here.")).toBeInTheDocument();
    await user.click(screen.getByLabelText("Only in docs"));
    await user.selectOptions(screen.getByLabelText("Most results"), "Up to 20");
    await user.type(screen.getByLabelText("Query"), "returns{Enter}");
    expect(await screen.findByText("No results.")).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/knowledge/retrieve")[0]!.body).toEqual({ query: "returns", top_k: 20 });
  });

  it("starts with a way to make the first collection", async () => {
    const { user } = await setup({}, []);
    await user.click(await screen.findByRole("button", { name: "Make your first collection" }));
    expect(screen.getByRole("dialog", { name: "New collection" })).toBeInTheDocument();
  });
});

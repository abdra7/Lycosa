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
const row = (name: string) => screen.findByRole("button", { name: new RegExp(`^${name}`) });
const list = () => within(screen.getByRole("navigation", { name: "Collections" }));
const does = async (user: ReturnType<typeof userEvent.setup>, name: string, what: string) => { await user.click(await screen.findByRole("button", { name: `Actions for ${name}` })); await user.click(screen.getByRole("menuitem", { name: what })); };

describe("the Knowledge page", () => {
  it("opens the first collection, and shows what each one has", async () => {
    await setup();
    expect(await screen.findByRole("heading", { name: "docs" })).toBeInTheDocument();
    expect(await screen.findByText("guide.pdf")).toBeInTheDocument();
    expect(await row("docs")).toHaveAccessibleDescription("1 document");
    expect(await row("store")).toHaveAccessibleDescription("0 documents");
    expect(screen.getByRole("heading", { name: "docs" }).parentElement).toHaveTextContent("Ready");
    await userEvent.setup().click(screen.getByRole("button", { name: /^Show the cards/ }));
    expect(screen.getByRole("region", { name: "This collection" })).toHaveTextContent("Documents1Chunks4Finds byKeyword search");
  });

  it("says nothing about a number that an older controller doesn't send", async () => {
    await setup(undefined, [{ id: "c1", name: "docs", embedding_backend: "hashing" }]);
    expect(await row("docs")).not.toHaveAccessibleDescription(/document/);
  });

  it("opens a collection with the keyboard, like with the mouse", async () => {
    const { user } = await setup();
    (await row("store")).focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: "No documents in this collection" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "store" }).parentElement).toHaveTextContent("Empty");
    expect(screen.getByRole("button", { name: "Choose files" })).toBeEnabled();
  });

  it("names the documents that couldn't be read in the status", async () => {
    await setup({ c1: [guide, { ...guide, id: "d2", filename: "old.doc", status: "failed", error: "Save it as .docx" }] });
    expect(await screen.findByText(/Save it as \.docx/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "docs" }).parentElement).toHaveTextContent("1 of 2 not read");
  });

  it("finds a collection by its name or description", async () => {
    const { user } = await setup();
    const find = await screen.findByLabelText("Search collections");
    await user.type(find, "SHOP");
    expect(list().getByRole("button", { name: /^store/ })).toBeInTheDocument();
    expect(list().queryByRole("button", { name: /^docs/ })).not.toBeInTheDocument();
    // what is open stays open: a search isn't a choice
    expect(screen.getByRole("heading", { name: "docs" })).toBeInTheDocument();
    await user.clear(find);
    await user.type(find, "nothing like it");
    expect(screen.getByRole("status")).toHaveTextContent("No collection has “nothing like it”");
  });

  it("changes a description, and says why the name stays", async () => {
    const { fake, user } = await setup();
    await does(user, "docs", "Change the description…");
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
    await does(user, "store", "Delete…");
    expect(fake.apiCall("DELETE", "/api/v1/knowledge/collections/c2")).toHaveLength(0);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(fake.apiCall("DELETE", "/api/v1/knowledge/collections/c2")).toHaveLength(1));
  });

  it("tries a question in all collections, with as many results as chosen", async () => {
    const { fake, user } = await setup();
    await user.click(await screen.findByRole("tab", { name: "Try a question" }));
    const retrieve = screen.getByRole("button", { name: "Retrieve" });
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

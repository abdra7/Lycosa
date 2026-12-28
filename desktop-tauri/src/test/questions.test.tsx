// An agent asks the user, and shows its task list (Sprint 22, part D).
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import type { ApiCall } from "../ipc/transport";
import { apiError, signedIn } from "./fakeTransport";
import { renderApp } from "./render";

const NOW = "2026-12-28T09:00:00Z";
type Event = { seq: number; kind: string; created_at: string; payload: Record<string, unknown> };
const event = (seq: number, kind: string, payload: Record<string, unknown>): Event => ({ seq, kind, created_at: NOW, payload });
const session = (status: "running" | "awaiting_approval" | "idle" | "stopped", asks: "question" | "approval" | null = null): CliSession => ({
  id: "a", workspace_id: "w1", name: "Prices", archived: false, node_id: null, tasks: [], created_at: NOW,
  settings: { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent", node_id: "n1", workspace: "/lab", cloud_consent: false } },
  agent: { session_id: "a", mode: "agent", status, last_error: null, asks },
});
const QUESTION = event(2, "question", { question_id: "q1", call_id: "c1", question: "Which prices go into the list?", options: [{ answer: "Only the drinks", detail: "12 rows" }, { answer: "Drinks and cakes" }] });
const STEPS = [{ text: "Read the price list", status: "done" }, { text: "Write the new prices", status: "working" }, { text: "Check them", status: "open" }];

const open = async (events: () => Event[], one: () => CliSession, more: (fake: ReturnType<typeof signedIn>) => void = () => {}) => {
  const fake = signedIn().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: NOW }])
    .route("GET /api/v1/cli/workspaces/:id/sessions", () => [one()])
    .route("GET /api/v1/agent/sessions/:id/events", events);
  more(fake);
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  return { fake, user };
};
const SENT = "/api/v1/agent/sessions/a/questions/q1";

it("shows the question with its answers, and sends the one that was pressed", async () => {
  let events = [QUESTION];
  let now = session("awaiting_approval", "question");
  const { fake, user } = await open(() => events, () => now, (f) => f.route("POST /api/v1/agent/sessions/:id/questions/:question", () => {
    events = [QUESTION, event(3, "answer", { question_id: "q1", call_id: "c1", answer: "Drinks and cakes" })];
    now = session("running");
    return {};
  }));
  const card = await screen.findByRole("group", { name: "The agent asks you" });
  expect(card).toHaveTextContent("Which prices go into the list?");
  expect(card).toHaveTextContent("12 rows");
  expect(within(card).queryByRole("button", { name: /Approve|Yes/ })).toBeNull();
  expect(screen.getByRole("textbox", { name: "Command for Prices" })).toHaveAttribute("placeholder", "Waiting for your answer…");
  expect(screen.getByText(/waiting for your answer/)).toBeInTheDocument();
  await user.click(within(card).getByRole("button", { name: /^Drinks and cakes/ }));
  await waitFor(() => expect(fake.apiCall("POST", SENT).map((c) => c.body)).toEqual([{ answer: "Drinks and cakes" }]));
  const answered = await screen.findByRole("group", { name: "The agent asked you" });
  expect(answered).toHaveTextContent("Your answer: Drinks and cakes");
  expect(within(answered).queryAllByRole("button")).toEqual([]);
});

it("takes own words, and nothing empty", async () => {
  const { fake, user } = await open(() => [QUESTION], () => session("awaiting_approval", "question"), (f) => f.route("POST /api/v1/agent/sessions/:id/questions/:question", {}));
  const card = await screen.findByRole("group", { name: "The agent asks you" });
  const send = within(card).getByRole("button", { name: "Send" });
  expect(send).toBeDisabled();
  await user.type(within(card).getByRole("textbox", { name: "Your own answer" }), "  كل الأسعار  {Enter}");
  await waitFor(() => expect(fake.apiCall("POST", SENT).map((c) => c.body)).toEqual([{ answer: "كل الأسعار" }]));
});

it("an answer that could not be sent stays in its field", async () => {
  const { user } = await open(() => [QUESTION], () => session("awaiting_approval", "question"), (f) => f.route("POST /api/v1/agent/sessions/:id/questions/:question", () => { throw apiError(502, "No connection", "x"); }));
  const card = await screen.findByRole("group", { name: "The agent asks you" });
  const field = within(card).getByRole("textbox", { name: "Your own answer" });
  await user.type(field, "both{Enter}");
  await screen.findByText(/No connection/);
  expect(field).toHaveValue("both");
});

it("a question of a stopped task can't be answered any more", async () => {
  await open(() => [QUESTION, event(3, "stopped", {})], () => session("stopped"));
  const card = await screen.findByRole("group", { name: "The agent asked you" });
  expect(within(card).queryAllByRole("button")).toEqual([]);
  expect(card).toHaveTextContent("Not answered");
});

it("keeps the newest task list at the top, and folds it", async () => {
  await open(() => [event(1, "plan", { steps: [{ text: "An older list", status: "open" }] }), event(2, "plan", { steps: STEPS })], () => session("running"));
  const list = await screen.findByRole("region", { name: "Tasks of the agent" });
  expect(list).toHaveTextContent("1 of 3 done");
  expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Done: Read the price list", "Working: Write the new prices", "Open: Check them"]);
  expect(screen.queryByText(/An older list/)).toBeNull();
  // above the timeline and not in it, so it doesn't scroll away
  expect(screen.getByRole("log", { name: "Transcript for Prices" })).not.toContainElement(list);
  const fold = within(list).getByRole("button", { name: /Tasks/ });
  expect(fold).toHaveAttribute("aria-expanded", "true");
  await userEvent.setup().click(fold);
  expect(within(list).queryAllByRole("listitem")).toEqual([]);
  expect(list).toHaveTextContent("Write the new prices"); // what it works on, in the one line
});

it("a finished list is one line", async () => {
  await open(() => [event(1, "plan", { steps: STEPS.map((s) => ({ ...s, status: "done" })) })], () => session("idle"));
  const list = await screen.findByRole("region", { name: "Tasks of the agent" });
  expect(list).toHaveTextContent("3 of 3 done");
  expect(within(list).queryAllByRole("listitem")).toEqual([]);
});

it("without a list there is nothing", async () => {
  await open(() => [event(1, "plan", { steps: STEPS }), event(2, "user", { text: "next" }), event(3, "plan", { steps: [] })], () => session("idle"));
  await screen.findByText("› next");
  expect(screen.queryByRole("region", { name: "Tasks of the agent" })).toBeNull();
});

it("a very long timeline shows its end, with the question in it (F-47)", async () => {
  const all = [...Array.from({ length: 1_100 }, (_, i) => event(i + 1, "assistant", { text: `step ${i + 1}` })), { ...QUESTION, seq: 1_101 }];
  const { fake } = await open(() => [], () => session("awaiting_approval", "question"), (f) =>
    f.route("GET /api/v1/agent/sessions/:id/events", (call: ApiCall) => {
      const after = Number(new Map(call.query ?? []).get("after") ?? 0);
      return all.filter((e) => e.seq > after).slice(0, 500); // as the controller answers
    }));
  expect(await screen.findByRole("group", { name: "The agent asks you" }, { timeout: 15_000 })).toBeInTheDocument();
  // what is known already isn't asked for again
  const asked = fake.apiCalls.filter((c) => c.path.endsWith("/events")).map((c) => new Map(c.query ?? []).get("after"));
  expect(asked.slice(0, 3)).toEqual(["0", "500", "1000"]);
  expect(asked.slice(3).every((a) => a === "1101")).toBe(true);
}, 30_000);

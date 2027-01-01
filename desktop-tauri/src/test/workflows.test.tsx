import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { agentProblem, agentState, type AgentRun, type WorkflowAgent } from "../api/agentWorkflows";
import { DEFAULT_CLI_SETTINGS } from "../api/cli";
import { changedFiles } from "../features/workflows/board/AgentPanel";
import { inkOn } from "../features/workflows/board/color";
import { boundsOf, CARD_H, CARD_W, CIRCLE, depths, FIRST_W, fit, following, layout, lines, zoomAt, type Boxes, type Item } from "../features/workflows/board/layout";
import { drawnAt, length, logOf, piecesOf } from "../features/workflows/board/timeline";
import { apiError, signedIn, type FakeTransport } from "./fakeTransport";
import { renderApp } from "./render";

const item = (id: string, depends_on: string[] = [], position: Item["position"] = null): Item => ({ id, depends_on, position });
const TEAM = [item("lead"), ...["a", "b", "c", "d"].flatMap((k) => [item(k, ["lead"]), item(`${k}1`, [k]), item(`${k}2`, [k])])];
const none = new Set<string>();
const clash = (boxes: Boxes) => {
  const all = [...boxes];
  return all.flatMap(([a, x], i) => all.slice(i + 1).filter(([, y]) => x.x < y.x + y.w && y.x < x.x + x.w && x.y < y.y + y.h && y.y < x.y + x.h).map(([b]) => `${a}/${b}`));
};

describe("the board's layout", () => {
  it("puts every agent below the ones before it, and none on another", () => {
    for (const room of [{ w: 1300, h: 460 }, { w: 700, h: 900 }]) {
      const boxes = layout(TEAM, none, room);
      expect(boxes.size).toBe(13);
      expect(clash(boxes)).toEqual([]);
      for (const i of TEAM) for (const d of i.depends_on) expect(boxes.get(i.id)!.y).toBeGreaterThanOrEqual(boxes.get(d)!.y + boxes.get(d)!.h);
    }
  });

  it("is wide in a wide window and tall in a narrow one", () => {
    const [wide, tall] = [boundsOf(layout(TEAM, none, { w: 1300, h: 460 })), boundsOf(layout(TEAM, none, { w: 700, h: 900 }))];
    expect(wide.w).toBeGreaterThan(tall.w);
    expect(wide.h).toBeLessThan(tall.h);
  });

  it("gives the first agent a wider card in the middle", () => {
    const boxes = layout([item("a"), item("b", ["a"]), item("c", ["a"])], none);
    const [a, b, c] = ["a", "b", "c"].map((k) => boxes.get(k)!);
    expect(a!.w).toBe(FIRST_W);
    expect(a!.x + a!.w / 2).toBe((b!.x + c!.x + CARD_W) / 2);
  });

  it("keeps moved cards and finds free places for new ones", () => {
    const boxes = layout([item("a", [], { x: 10, y: 20 }), item("b", ["a"], { x: 10, y: 20 + CARD_H + 52 }), item("n", ["a"]), item("free")], none);
    expect(boxes.get("a")).toMatchObject({ x: 10, y: 20 });
    expect(boxes.get("n")!.y).toBe(20 + CARD_H + 52);
    expect(clash(boxes)).toEqual([]);
  });

  it("folds a card to a circle in its middle, and none lies on another", () => {
    const some = new Set(["lead", "a", "a1"]);
    for (const room of [{ w: 1300, h: 460 }, { w: 700, h: 900 }]) expect(clash(layout(TEAM, some, room))).toEqual([]);
    const moved = [item("a", [], { x: 100, y: 20 }), item("b", ["a"], { x: 100, y: 400 })];
    const [open, folded] = [layout(moved, none), layout(moved, new Set(["a"]))];
    const middle = (b: { x: number; w: number }) => b.x + b.w / 2;
    expect(middle(folded.get("a")!)).toBe(middle(open.get("a")!));
    expect(folded.get("a")!.x - folded.get("a")!.round!).toBe(100); // its card's place, to be saved when it is moved
    expect(folded.get("a")!.h).toBeGreaterThan(CIRCLE); // room for its name
    expect(lines(moved, folded)[0]!.path).toMatch(new RegExp(`^M${middle(folded.get("a")!)} `));
  });

  it("survives a circle, a missing agent and an empty workflow", () => {
    const circle = [item("a", ["c"]), item("b", ["a"]), item("c", ["b", "gone"])];
    expect(layout(circle, none).size).toBe(3);
    expect(lines(circle, layout(circle, none))).toHaveLength(3);
    expect(layout([], none).size).toBe(0);
    expect(fit(boundsOf(new Map()), { w: 900, h: 500 }).zoom).toBe(1);
  });

  it("knows who works after whom", () => {
    expect([...following(TEAM, "a")]).toEqual(["a", "a1", "a2"]);
    expect(depths([...TEAM, item("report", ["lead", "a1"])]).get("report")).toBe(3);
  });

  it("zooms around the pointer", () => {
    const at = { x: 300, y: 200 };
    const world = (v: { zoom: number; x: number; y: number }) => [(at.x - v.x) / v.zoom, (at.y - v.y) / v.zoom];
    const view = { zoom: 0.8, x: 40, y: -10 };
    const next = zoomAt(view, 1.2, at);
    expect(next.zoom).toBe(1.2);
    world(next).forEach((v, i) => expect(v).toBeCloseTo(world(view)[i]!));
  });

  it("draws on a color in the ink that is easier to see", () => {
    expect([inkOn("#a8c7fa"), inkOn("#ffff00"), inkOn("#1b2a6b"), inkOn("#000000")]).toEqual(["#13294b", "#13294b", "#ffffff", "#ffffff"]);
  });
});

describe("the bar of a run", () => {
  const at = (s: number) => new Date(Date.UTC(2026, 11, 23, 9, 0, s)).toISOString();
  const worked = (name: string, from: number, to: number | null) => ({ name, status: to === null ? "running" as const : "succeeded" as const, error: null, started_at: at(from), finished_at: to === null ? null : at(to) });
  const RUN: AgentRun = { id: "r", workspace_id: "w1", input: "x", status: "succeeded", error: null, started_at: at(0), finished_at: at(108), started_by: "Every morning",
    steps: { clock: worked("Clock", 0, 1), look: worked("Look", 1, 42), write: worked("Write", 44, 76), keep: worked("Keep", 44, 62), send: { ...worked("Send", 82, 108), status: "failed", error: "No right to send." }, wait: { ...worked("Wait", 0, 0), status: "waiting", started_at: null, finished_at: null } } };
  const now = Date.parse(at(200)) / 1000;

  it("has a bar for each agent that worked, and those at the same time below each other", () => {
    const { pieces, rows, seconds } = piecesOf(RUN, now);
    expect(pieces.map((p) => [p.id, p.from, p.to, p.row])).toEqual([["clock", 0, 1, 0], ["look", 1, 42, 0], ["write", 44, 76, 0], ["keep", 44, 62, 1], ["send", 82, 108, 0]]);
    expect([rows, length(seconds), length(59.6), length(3725)]).toEqual([2, "1m 48s", "1m 00s", "1h 02m"]);
  });

  it("grows while the run works", () => {
    const live = { ...RUN, status: "running" as const, finished_at: null, steps: { look: worked("Look", 1, null) } };
    expect(piecesOf(live, Date.parse(at(31)) / 1000)).toMatchObject({ seconds: 31, pieces: [{ from: 1, to: 31, live: true }] });
  });

  it("shows one second of a long run too, beside the next one and inside the bar", () => {
    const { pieces, seconds } = piecesOf(RUN, now);
    const places = drawnAt(pieces, seconds);
    expect(places[0]!.width).toBeGreaterThan(2);
    expect(places[1]!.left).toBeGreaterThan(places[0]!.left + places[0]!.width);
    expect(Math.max(...places.map((p) => p.left + p.width))).toBeLessThanOrEqual(100.001);
  });

  it("is told in words by the log, in the order of time", () => {
    expect(logOf(RUN).map((l) => l.text)).toEqual(["Every morning started the run", "Clock started", "Clock finished after 1s", "Look started", "Look finished after 41s", "Write started", "Keep started", "Keep finished after 18s", "Write finished after 32s", "Send started", "Send failed after 26s. No right to send.", "The run is finished"]);
  });
});

const agent = (id: string, name: string, more: Partial<WorkflowAgent> = {}): WorkflowAgent => ({
  id, workspace_id: "w1", name, archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null,
  created_at: "2026-12-23T08:00:00Z", purpose: null, color: null, depends_on: [], position: null, ...more,
});
const task = (id: string, prompt: string, output: string | null, status = "succeeded") => ({
  id, type: "general", status, payload: { prompt }, result: output === null ? null : { output, model: "llama3.2:1b", node_name: "gpu-box", usage: { total_tokens: 34 } },
  error: null, node_id: null, queued_at: "2026-12-23T08:01:00Z", finished_at: status === "succeeded" ? "2026-12-23T08:01:05Z" : null, executions: [],
}) as unknown as WorkflowAgent["tasks"][number];
const run = (status: AgentRun["status"], steps: Record<string, string>): AgentRun => ({
  id: "r1", workspace_id: "w1", input: "Build a shop", status, error: null, started_at: "2026-12-23T09:00:00Z", finished_at: status === "running" ? null : "2026-12-23T09:01:00Z",
  steps: Object.fromEntries(Object.entries(steps).map(([id, s]) => [id, { name: id, status: s as never, error: null, started_at: null, finished_at: null }])),
});

/** A controller with one workflow whose agents the test can change. */
function controller(agents: WorkflowAgent[], latest: AgentRun | null = null) {
  const state = { agents, run: latest };
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", (call: { query?: [string, string][] }) => (call.query?.[0]?.[1] === "workflow" ? [{ id: "w1", name: "Online shop", created_at: "" }] : [{ id: "cli1", name: "agent-lab", created_at: "" }]))
    .route("GET /api/v1/cli/workspaces/:id/board", () => ({ ...state }))
    .route("GET /api/v1/cli/workspaces/:id/sessions", [])
    .route("GET /api/v1/cli/workspaces/:id/runs", () => (state.run ? [state.run] : []))
    .route("PATCH /api/v1/cli/sessions/:id", (call: { body?: unknown }, [id]: string[]) => {
      state.agents = state.agents.map((a) => (a.id === id ? { ...a, ...(call.body as object) } : a));
      return state.agents.find((a) => a.id === id);
    });
  return { fake, state };
}
const openBoard = async (fake: FakeTransport) => {
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Workflows" }));
  return user;
};
const card = (name: string) => screen.findByRole("article", { name });
const LEAD = agent("lead", "Lead", { purpose: "Split the work" });
const BACK = agent("back", "Backend", { depends_on: ["lead"], color: "#3fa66b" });

beforeEach(() => localStorage.clear());

describe("the board of agents", () => {
  it("starts with a new workflow and a first agent", async () => {
    const { fake, state } = controller([]);
    let flows: unknown[] = [];
    fake.route("GET /api/v1/cli/workspaces", () => flows)
      .route("POST /api/v1/cli/workspaces", (call: { body?: unknown }) => { flows = [{ id: "w1", name: (call.body as { name: string }).name, created_at: "" }]; return flows[0]; })
      .route("POST /api/v1/cli/workspaces/:id/sessions", (call: { body?: unknown }) => { state.agents = [agent("n1", "", call.body as object)]; return state.agents[0]; });
    const user = await openBoard(fake);
    await user.click((await screen.findAllByRole("button", { name: "New workflow" }))[0]!);
    await user.type(screen.getByLabelText("Workflow name"), "Shop{Enter}");
    await user.click(await screen.findByRole("button", { name: "Add a node" })); // one, also on an empty board
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Name"), "Writer");
    await user.type(within(dialog).getByLabelText("Job"), "Write the text");
    await user.click(within(dialog).getByRole("button", { name: "Teal" }));
    await user.click(within(dialog).getByRole("button", { name: "Create agent" }));
    expect(await card("Writer")).toHaveTextContent("Write the text");
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces")[0]!.body).toEqual({ name: "Shop", kind: "workflow" });
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/sessions")[0]!.body).toMatchObject({ name: "Writer", purpose: "Write the text", color: "#2ba8a0", depends_on: [], position: null });
  });

  it("changes a card's color from its menu, and only that", async () => {
    const { fake } = controller([LEAD, BACK]);
    const user = await openBoard(fake);
    expect((await card("Backend")).style.getPropertyValue("--agent")).toBe("#3fa66b");
    await user.click(screen.getByRole("button", { name: "Actions for Backend" }));
    await user.click(within(screen.getByRole("menu", { name: "Actions for Backend" })).getByRole("button", { name: "Violet" }));
    expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/back")[0]!.body).toEqual({ color: "#8e7ce6" });
    await waitFor(async () => expect((await card("Backend")).style.getPropertyValue("--agent")).toBe("#8e7ce6"));
  });

  it("folds a card to a circle and opens it again, and keeps it after a restart", async () => {
    const { fake } = controller([LEAD, BACK]);
    const user = await openBoard(fake);
    await user.click(await screen.findByRole("button", { name: "Fold the card of Backend" }));
    expect(await card("Backend")).toHaveClass("wf-circle");
    expect(screen.queryByLabelText("Prompt for Backend")).toBeNull();
    expect(JSON.stringify({ ...localStorage })).toContain("back");
    // a click with the mouse is the board's, which also drags it
    const disc = screen.getByRole("button", { name: "Open the card of Backend" });
    fireEvent.pointerDown(disc, { clientX: 5, clientY: 5, button: 0 });
    fireEvent.pointerUp(disc, { clientX: 5, clientY: 5, button: 0 });
    expect(await screen.findByLabelText("Prompt for Backend")).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Agent: Backend" })).toBeNull(); // it opens the card, not more
    await user.click(screen.getByRole("button", { name: "Fold all the cards" }));
    expect(document.querySelectorAll(".wf-circle")).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Open all the cards" }));
    expect(document.querySelectorAll(".wf-circle")).toHaveLength(0);
  });

  it("shows who worked how long, and opens an agent from there and from the log", async () => {
    const latest = run("succeeded", { lead: "succeeded", back: "succeeded" });
    Object.assign(latest.steps["lead"]!, { name: "Lead", started_at: "2026-12-23T09:00:00Z", finished_at: "2026-12-23T09:00:20Z" });
    Object.assign(latest.steps["back"]!, { name: "Backend", started_at: "2026-12-23T09:00:20Z", finished_at: "2026-12-23T09:01:00Z" });
    const { fake } = controller([LEAD, BACK], latest);
    const user = await openBoard(fake);
    const bar = await screen.findByRole("group", { name: "The last run: 1m 00s" });
    await user.click(within(bar).getByRole("button", { name: "Backend · 40s" }));
    expect(await screen.findByRole("complementary", { name: "Agent: Backend" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Log" }));
    await user.click(within(screen.getByRole("log", { name: "" })).getByRole("button", { name: "Lead finished after 20s" }));
    expect(await screen.findByRole("complementary", { name: "Agent: Lead" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Hide the log" }));
    expect(screen.queryByRole("button", { name: "Lead finished after 20s" })).toBeNull();
  });

  it("lists the agents with what they work with, and only those in one state", async () => {
    const asks = { ...BACK, settings: { ...DEFAULT_CLI_SETTINGS, agent: { ...DEFAULT_CLI_SETTINGS.agent, mode: "agent" as const } }, agent: { session_id: "s", mode: "agent", status: "awaiting_approval", last_error: null } } as unknown as WorkflowAgent;
    const { fake } = controller([LEAD, asks]);
    fake.route("GET /api/v1/agent/sessions/:id/events", []);
    const user = await openBoard(fake);
    await card("Lead");
    await user.click(within(screen.getByRole("toolbar", { name: "Workflow" })).getByRole("button", { name: "Agents" }));
    expect(await screen.findByRole("heading", { name: "Agents" })).toBeInTheDocument();
    expect(await card("Lead")).toHaveTextContent("Split the work");
    await user.click(screen.getByRole("tab", { name: "Needs you" }));
    expect(screen.queryByRole("article", { name: "Lead" })).toBeNull();
    expect(await card("Backend")).toHaveTextContent("Needs approval");
    await user.click(within(await card("Backend")).getByRole("button", { name: "Backend" }));
    expect(await screen.findByRole("complementary", { name: "Agent: Backend" })).toBeInTheDocument();
  });

  it("prompts an agent from its card and shows the answer in its chat", async () => {
    const { fake, state } = controller([LEAD, BACK]);
    fake.route("POST /api/v1/cli/sessions/:id/tasks", () => {
      const done = task("t1", "Use Postgres", "One table for users.");
      state.agents = [LEAD, { ...BACK, tasks: [done], tokens: { prompt: 28, completion: 6, total: 34, estimated: true, uncounted_turns: 0 } }];
      return done;
    });
    const user = await openBoard(fake);
    await user.type(await screen.findByLabelText("Prompt for Backend"), "Use Postgres{Enter}");
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/sessions/back/tasks")[0]!.body).toEqual({ prompt: "Use Postgres" }));
    expect(await within(await card("Backend")).findByText("Done")).toBeInTheDocument();
    expect(within(await card("Backend")).getByText("≈ 34 tok")).toHaveAttribute("title", expect.stringContaining("28 in, 6 out"));
    await user.click(within(await card("Backend")).getByText("Backend"));
    const panel = await screen.findByRole("complementary", { name: "Agent: Backend" });
    expect(within(panel).getByText("One table for users.")).toBeInTheDocument();
    expect(within(panel).getByText("llama3.2:1b on gpu-box")).toBeInTheDocument();
    expect(within(panel).getByText("Also gets the latest answers of Lead.")).toBeInTheDocument();
  });

  it("gives a refused prompt back to the card", async () => {
    const { fake } = controller([LEAD]);
    fake.route("POST /api/v1/cli/sessions/:id/tasks", () => { throw apiError(409, "This session is running."); });
    const user = await openBoard(fake);
    const input = await screen.findByLabelText("Prompt for Lead");
    await user.type(input, "hi{Enter}");
    expect(await screen.findByText(/Lead: .*running/)).toBeInTheDocument();
    await waitFor(() => expect(input).toHaveValue("hi"));
  });

  it("connects two agents by a line, and refuses a circle before asking", async () => {
    const { fake } = controller([LEAD, BACK, agent("ui", "UI")]);
    await openBoard(fake);
    const board = await screen.findByTestId("workflow-board");
    const middle = (name: string, extra = 0) => {
      const [, x, y, zoom] = /translate\((-?[\d.]+)px, (-?[\d.]+)px\) scale\(([\d.]+)\)/.exec(board.querySelector<HTMLElement>(".wf-world")!.style.transform)!.map(Number);
      const s = screen.getByRole("article", { name }).style;
      return { clientX: x! + (parseFloat(s.left) + parseFloat(s.width) / 2) * zoom!, clientY: y! + (parseFloat(s.top) + parseFloat(s.height) / 2 + extra) * zoom!, button: 0 };
    };
    const draw = (from: string, to: string) => {
      const port = screen.getByRole("button", { name: `Add an agent after ${from}` });
      fireEvent.pointerDown(port, middle(from, CARD_H / 2));
      fireEvent.pointerMove(board, middle(to));
      fireEvent.pointerUp(board, middle(to));
    };
    draw("Backend", "UI");
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/ui")[0]!.body).toEqual({ depends_on: ["back"] }));
    expect(await screen.findByRole("button", { name: "Remove the connection from Backend to UI" })).toBeInTheDocument();
    draw("UI", "Lead");
    expect(await screen.findByText(/would make a circle/)).toBeInTheDocument();
    expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/lead")).toHaveLength(0);
  });

  it("disconnects, and connects again from the side panel", async () => {
    const { fake } = controller([LEAD, BACK]);
    const user = await openBoard(fake);
    await user.click(await screen.findByRole("button", { name: "Remove the connection from Lead to Backend" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/back")[0]!.body).toEqual({ depends_on: [] }));
    await user.click(within(await card("Backend")).getByText("Backend"));
    await user.selectOptions(await screen.findByLabelText("Add a dependency"), "Lead");
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/back")[1]!.body).toEqual({ depends_on: ["lead"] }));
  });

  it("runs the workflow and shows how far each agent is", async () => {
    const { fake, state } = controller([LEAD, BACK]);
    fake.route("POST /api/v1/cli/workspaces/:id/runs", () => (state.run = run("running", { lead: "running", back: "waiting" })))
      .route("POST /api/v1/cli/runs/:id/stop", () => (state.run = run("stopped", { lead: "stopped", back: "skipped" })));
    const user = await openBoard(fake);
    await card("Lead");
    await user.click(screen.getByRole("button", { name: "Run workflow" }));
    await user.type(screen.getByLabelText("What should they do?"), "Build a shop");
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Run" }));
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/runs")[0]!.body).toEqual({ input: "Build a shop" });
    expect(await screen.findByText("Running · 0 of 2 finished")).toBeInTheDocument();
    expect(within(await card("Lead")).getByText("Running")).toBeInTheDocument();
    expect(within(await card("Backend")).getByText("Waiting")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(await screen.findByText(/Last run: stopped/)).toBeInTheDocument();
    expect(within(await card("Backend")).getByText("Skipped")).toBeInTheDocument();
  });

  it("is run from the search of Lycosa, on any page", async () => {
    const { fake } = controller([LEAD, BACK]);
    renderApp(fake);
    const user = userEvent.setup();
    await screen.findByRole("button", { name: "Workflows" });
    await user.keyboard("{Control>}k{/Control}");
    await user.keyboard("run online");
    await user.click(await screen.findByRole("option", { name: /^Run Online shop/ }));
    expect(await screen.findByRole("dialog", { name: /Run/ })).toHaveTextContent("2 agents get this text");
  });

  it("says why an agent waits for its model, and until when", async () => {
    const waits = run("running", { lead: "waiting", back: "waiting" });
    Object.assign(waits.steps["lead"]!, { error: "Too many requests to this model.", retry_at: new Date(2026, 11, 23, 12, 41, 5).toISOString() });
    const { fake } = controller([LEAD, BACK], waits);
    const user = await openBoard(fake);
    expect(await card("Lead")).toHaveTextContent("Will try again");
    expect(await card("Lead")).toHaveTextContent("Too many requests to this model. Trying again at 12:41:05.");
    expect(screen.getByText("1 will try again")).toBeInTheDocument();
    expect(within(await card("Backend")).getByText("Waiting")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run again from here" })).toBeNull();
    // the side panel says it too: a card's text can be cut
    await user.click(within(await card("Lead")).getByText("Lead"));
    expect(within(screen.getByRole("complementary", { name: "Agent: Lead" })).getByRole("status")).toHaveTextContent("Trying again at 12:41:05.");
  });

  it("runs a failed agent again with the same text, from its card or its panel", async () => {
    const failed = run("failed", { lead: "failed", back: "skipped" });
    failed.steps["lead"]!.error = "Too many requests to this model. Run again from here later.";
    failed.steps["back"]!.error = "Lead didn't finish";
    const { fake, state } = controller([LEAD, BACK], failed);
    fake.route("POST /api/v1/cli/workspaces/:id/runs", () => (state.run = run("running", { lead: "running", back: "waiting" })));
    const user = await openBoard(fake);
    expect(await card("Lead")).toHaveTextContent("Too many requests to this model.");
    // the skipped one needs Lead's answer, so only Lead offers it
    expect(await card("Backend")).toHaveTextContent("Lead didn't finish");
    await user.click(screen.getByRole("button", { name: "Run again from here" }));
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/runs")[0]!.body).toEqual({ input: "Build a shop", start_at: "lead" });
    expect(await screen.findByText("Running · 0 of 2 finished")).toBeInTheDocument();
    expect(await card("Lead")).toHaveTextContent("Split the work");
    state.run = failed;
    await user.click(within(await card("Lead")).getByText("Lead"));
    const panel = screen.getByRole("complementary", { name: "Agent: Lead" });
    await user.click(await within(panel).findByRole("button", { name: "Run again from here" }, { timeout: 4000 }));
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/runs")).toHaveLength(2);
  });

  it("runs only from one agent on", async () => {
    const { fake, state } = controller([LEAD, BACK]);
    fake.route("POST /api/v1/cli/workspaces/:id/runs", () => (state.run = run("running", { back: "running" })));
    const user = await openBoard(fake);
    await card("Backend");
    await user.click(screen.getByRole("button", { name: "Actions for Backend" }));
    await user.click(screen.getByRole("menuitem", { name: "Run from here" }));
    expect(screen.getByText(/One agent gets this text/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("What should they do?"), "Again");
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Run" }));
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/runs")[0]!.body).toEqual({ input: "Again", start_at: "back" });
  });

  it("asks for an approval in the agent's chat, and lists the files it changed", async () => {
    const tools = { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent" as const, node_id: "n1", workspace: "C:\\lab", cloud_consent: true } };
    const { fake } = controller([agent("w", "Worker", { settings: tools, agent: { session_id: "s1", mode: "agent", status: "awaiting_approval", last_error: null } })]);
    const at = "2026-12-23T08:00:00Z";
    fake.route("GET /api/v1/agent/sessions/:id/events", [
      { seq: 1, kind: "user", payload: { text: "Tidy the folder" }, created_at: at },
      { seq: 2, kind: "tool_result", payload: { tool: "write_file", status: "succeeded", checkpoint_id: "c1", affected_paths: [{ path: "src/a.py", change: "created" }] }, created_at: at },
      { seq: 3, kind: "approval_requested", payload: { approval_id: "p1", tool: "delete_file", risk: "destructive", arguments: { path: "old.txt" } }, created_at: at },
    ]).route("POST /api/v1/agent/sessions/:id/approvals/:approval", {});
    const user = await openBoard(fake);
    expect(within(await card("Worker")).getByText("Needs approval")).toBeInTheDocument();
    expect(screen.getByText("1 needs approval")).toBeInTheDocument();
    await user.click(within(await card("Worker")).getByText("Worker"));
    await user.click(await screen.findByRole("button", { name: "Approve" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/agent/sessions/s1/approvals/p1")[0]!.body).toEqual({ decision: "approve" }));
    await user.click(screen.getByRole("tab", { name: "Files" }));
    expect(await screen.findByText("src/a.py")).toBeInTheDocument();
  });

  it("offers the mode and the folder of the agent before it, and asks for the consent", async () => {
    const lead = agent("lead", "Lead", { node_id: null, settings: { ...DEFAULT_CLI_SETTINGS, llm_account_id: "acc", model: "gpt-x", agent: { mode: "autonomous", node_id: "n1", workspace: "C:\\lab", cloud_consent: true } } });
    const { fake, state } = controller([lead]);
    fake.route("POST /api/v1/cli/workspaces/:id/sessions", (call: { body?: unknown }) => { const made = agent("n", "", call.body as object); state.agents = [lead, made]; return made; })
      .route("GET /api/v1/llm/accounts", [{ id: "acc", provider_name: "OpenAI", label: "Work", is_local: false, usable: true, status: "active" }])
      .route("GET /api/v1/nodes", [{ id: "n1", name: "ABD-PC", status: "online" }, { id: "n2", name: "Other", status: "online" }])
      .route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: ["C:\\other", "C:\\lab"], tools: [], commands: { available: false } });
    const user = await openBoard(fake);
    await card("Lead");
    screen.getByRole("button", { name: "Add an agent after Lead" }).focus();
    await user.keyboard("{Enter}");
    const dialog = within(screen.getByRole("dialog", { name: "New sub-agent" }));
    const modes = within(dialog.getByRole("group", { name: "What it may do" }));
    expect(modes.getByRole("button", { name: "Autonomous" })).toHaveAttribute("aria-pressed", "true");
    expect(await dialog.findByLabelText("Workspace folder")).toHaveValue("C:\\lab");
    await user.type(dialog.getByLabelText("Name"), "Next{Enter}");
    const consent = dialog.getByRole("checkbox", { name: /may go to OpenAI/ });
    expect(consent).not.toBeChecked();
    expect(dialog.getByRole("button", { name: "Create agent" })).toBeDisabled();
    await user.click(modes.getByRole("button", { name: "Plan" }));
    await user.click(consent);
    await user.click(dialog.getByRole("button", { name: "Create agent" }));
    await card("Next");
    const body = fake.apiCall("POST", "/api/v1/cli/workspaces/w1/sessions")[0]!.body as WorkflowAgent;
    expect(body).toMatchObject({ depends_on: ["lead"], settings: { llm_account_id: "acc", model: "gpt-x", agent: { mode: "plan", node_id: "n1", workspace: "C:\\lab", cloud_consent: true } } });
  });

  it("leaves the CLI page as it was", async () => {
    const { fake } = controller([LEAD]);
    const user = await openBoard(fake);
    await card("Lead");
    await user.click(screen.getByRole("button", { name: "CLI" }));
    expect(await screen.findByRole("button", { name: /workspace: agent-lab$/ })).toBeInTheDocument();
    expect(fake.apiCall("GET", "/api/v1/cli/workspaces").at(-1)!.query).toBeUndefined();
    expect(screen.queryByText("Lead")).not.toBeInTheDocument();
  });
});

it("shows what an agent does without asking, and takes it back", async () => {
  const tools = { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent" as const, node_id: "n1", workspace: "C:\\lab", cloud_consent: true } };
  const { fake } = controller([agent("w", "Worker", { settings: tools, agent: { session_id: "s1", mode: "agent", status: "idle", last_error: null } })]);
  let rules = [{ id: "r1", kind: "allow", pattern: "npm run *", created_at: "" }, { id: "r2", kind: "allow", pattern: "mcp__docs__search", created_at: "" }];
  fake.route("GET /api/v1/agent/sessions/:id/events", []).route("GET /api/v1/agent/sessions/:id/rules", () => rules)
    .route("DELETE /api/v1/agent/sessions/:id/rules/:rule", (_: unknown, [, rule]: string[]) => { rules = rules.filter((r) => r.id !== rule); return null; });
  const user = await openBoard(fake);
  await user.click(within(await card("Worker")).getByText("Worker"));
  await user.click(screen.getByRole("tab", { name: "Settings" }));
  expect(await screen.findByText("npm run *")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Ask again before npm run *" }));
  await waitFor(() => expect(screen.queryByText("npm run *")).toBeNull());
  expect(screen.getByText("mcp__docs__search")).toBeInTheDocument();
});

describe("the browser of an agent of a workflow", () => {
  const tools = { mode: "agent" as const, node_id: "n1", workspace: "C:\\lab\\shop", cloud_consent: true };
  const status = { session_id: "as1", mode: "agent" as const, status: "idle" as const, last_error: null };

  it("is off until it is turned on, says that a schedule waits for an answer, and why it can't work", async () => {
    const { fake, state } = controller([agent("chat", "Planner"), agent("be", "Reader", { settings: { ...DEFAULT_CLI_SETTINGS, agent: tools }, agent: status })]);
    fake.route("GET /api/v1/agent/sessions/:id/events", []).route("GET /api/v1/agent/sessions/:id/rules", [{ id: "r1", kind: "allow", pattern: "browser_click@github.com" }])
      .route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: [], tools: [], commands: {}, browser: { available: false, reason: "The browser is off on this computer." } });
    const user = await openBoard(fake);
    await user.click(within(await card("Planner")).getByText("Planner"));
    await user.click(screen.getByRole("tab", { name: "Settings" }));
    expect(screen.queryByRole("checkbox", { name: /use a browser/ })).toBeNull();
    await user.click(within(await card("Reader")).getByText("Reader"));
    await user.click(screen.getByRole("tab", { name: "Settings" }));
    const box = screen.getByRole("checkbox", { name: "Let it use a browser" });
    expect(box).not.toBeChecked();
    expect(screen.getByText(/also when a schedule or a webhook starts the workflow/)).toBeInTheDocument();
    expect(await screen.findByText("clicks on github.com")).toBeInTheDocument();
    await user.click(box);
    expect(await screen.findByText("The browser is off on this computer.")).toBeInTheDocument();
    expect(state.agents[1]!.settings.agent).toEqual({ ...tools, browser: true });
  });
});

describe("an agent's own copy of the project", () => {
  const tools = { mode: "agent" as const, node_id: "n1", workspace: "C:\\lab\\shop", cloud_consent: true };
  const status = (more = {}) => ({ session_id: "as1", mode: "agent" as const, status: "idle" as const, last_error: null, ...more });
  const withCopy = (id: string, name: string, more: Partial<WorkflowAgent> = {}) =>
    agent(id, name, { settings: { ...DEFAULT_CLI_SETTINGS, agent: { ...tools, worktree: true } }, agent: status({ worktree: { path: "C:\\x", branch: `lycosa/shop/${id}` } }), ...more });
  const work = { path: "C:\\x", branch: "lycosa/shop/be", into: "main", file_count: 2, conflicts: [], uncommitted: 0, files: [
    { path: "src/api.py", change: "modified", added: 1, removed: 1, diff: "@@ -1 +1 @@\n-old\n+new" }, { path: "logo.png", change: "created", added: 0, removed: 0, diff: "" }] };
  const openFiles = async (fake: FakeTransport, name = "Backend") => {
    fake.route("GET /api/v1/agent/sessions/:id/events", []);
    const user = await openBoard(fake);
    await user.click(within(await card(name)).getByText(name));
    await user.click(screen.getByRole("tab", { name: "Files" }));
    return user;
  };

  it("is a setting of agents with tools, and can be given to all of them", async () => {
    const plain = (id: string, name: string) => agent(id, name, { settings: { ...DEFAULT_CLI_SETTINGS, agent: tools }, agent: status() });
    const { fake, state } = controller([agent("chat", "Planner"), plain("be", "Backend"), plain("ui", "UI")]);
    fake.route("GET /api/v1/agent/sessions/:id/events", []).route("GET /api/v1/agent/sessions/:id/rules", []);
    const user = await openBoard(fake);
    await user.click(within(await card("Planner")).getByText("Planner"));
    await user.click(screen.getByRole("tab", { name: "Settings" }));
    expect(screen.queryByText("Where it works")).not.toBeInTheDocument();
    await user.click(within(await card("Backend")).getByText("Backend"));
    await user.click(screen.getByRole("tab", { name: "Settings" }));
    await user.click(screen.getByRole("checkbox", { name: /Its own copy/ }));
    await user.click(await screen.findByRole("button", { name: "Also for the other agent with tools" }));
    await waitFor(() => expect(state.agents.map((a) => a.settings.agent.worktree ?? false)).toEqual([false, true, true]));
    expect(state.agents[2]!.settings.agent).toEqual({ ...tools, worktree: true }); // its consent and folder are its own
  });

  it("shows what changed and merges it after a question", async () => {
    const { fake } = controller([withCopy("db", "Database"), agent("chat", "Planner", { depends_on: ["db"] }), withCopy("be", "Backend", { depends_on: ["chat"] })]);
    let merged = 0;
    fake.route("GET /api/v1/cli/sessions/:id/copy", () => (merged ? { ...work, files: [], file_count: 0 } : work))
      .route("POST /api/v1/cli/sessions/:id/copy/merge", () => { merged++; return { merged: true, into: "main", files: 2 }; });
    const user = await openFiles(fake);
    expect(await screen.findByText("lycosa/shop/be")).toBeInTheDocument();
    await user.click(screen.getByText(/What changed/));
    expect(screen.getByText("+new")).toHaveClass("wf-added");
    expect(screen.getByText("logo.png")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Merge into main" }));
    const question = await screen.findByRole("dialog", { name: "Merge into main?" });
    // the agent between them only chats, and has nothing to bring
    expect(question).toHaveTextContent("This also brings the work of Database.");
    expect(merged).toBe(0);
    await user.click(within(question).getByRole("button", { name: "Merge" }));
    expect(await screen.findByText("Nothing that isn't in your folder already.")).toBeInTheDocument();
    expect(merged).toBe(1);
    expect(screen.getByRole("button", { name: "Merge into main" })).toBeDisabled();
  });

  it("says why it can't be merged, and throws work away only after a question", async () => {
    const { fake } = controller([withCopy("be", "Backend")]);
    let conflicts = ["src/api.py"], gone = 0;
    fake.route("GET /api/v1/cli/sessions/:id/copy", () => ({ ...work, conflicts, uncommitted: 3 }))
      .route("POST /api/v1/cli/sessions/:id/copy/merge", () => { conflicts = ["src/api.py"]; throw apiError(409, "Both your folder and this agent changed the same lines in src/api.py."); })
      .route("DELETE /api/v1/cli/sessions/:id/copy", () => { gone++; return null; });
    const user = await openFiles(fake);
    expect(await screen.findByText(/Both sides changed the same lines in src\/api\.py/)).toBeInTheDocument();
    expect(screen.getByText(/3 changes without a commit/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Merge into main" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Throw away" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(gone).toBe(0);
    await user.click(screen.getByRole("button", { name: "Throw away" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Throw away" }));
    await waitFor(() => expect(gone).toBe(1));
  });

  it("says what happened to it in the agent's chat", async () => {
    const { fake } = controller([withCopy("be", "Backend")]);
    const said = [{ action: "opened", branch: "lycosa/shop/be", took: [], conflicts: [] }, { action: "updated", branch: "b", took: ["the folder"], conflicts: ["a.py"] }, { action: "merged", into: "main", files: 1 }, { action: "not_saved", error: "Add node_modules" }];
    fake.route("GET /api/v1/agent/sessions/:id/events", said.map((payload, i) => ({ seq: i + 1, kind: "worktree", payload, created_at: "2026-12-24T08:00:00Z" })));
    const user = await openBoard(fake);
    await user.click(within(await card("Backend")).getByText("Backend"));
    expect(await screen.findByText(/on the Git branch lycosa\/shop\/be/)).toBeInTheDocument();
    expect(screen.getByText(/what is new from the folder.*for the agent to solve: a\.py/)).toBeInTheDocument();
    expect(screen.getByText(/Merged into main: 1 file\./)).toBeInTheDocument();
    expect(screen.getByText(/isn't saved to its branch yet: Add node_modules/)).toBeInTheDocument();
  });
});

describe("the files an agent changed", () => {
  const at = "2026-12-23T08:00:00Z";
  const ran = (id: string, tool: string, args: object, change = "modified") => [
    { seq: 0, kind: "tool_call", payload: { call_id: id, tool, arguments: args }, created_at: at },
    { seq: 0, kind: "tool_result", payload: { call_id: id, tool, status: "succeeded", checkpoint_id: `c-${id}`, affected_paths: [{ path: "a.py", change }] }, created_at: at },
  ];
  const made = ran("1", "create_file", { path: "a.py", content: "one\ntwo\n" }, "created");
  const edit = (id: string, from: string, to: string) => ran(id, "edit_file", { path: "a.py", old_text: from, new_text: to });

  it("show every edit that is still there", () => {
    const events = [...made, ...edit("2", "one", "ONE"), ...edit("3", "two", "TWO")];
    expect(changedFiles(events)[0]!.edits).toEqual([{ removed: "", added: "one\ntwo\n" }, { removed: "one", added: "ONE" }, { removed: "two", added: "TWO" }]);
    const undone = [...events, { seq: 9, kind: "rollback", payload: { checkpoint_id: "c-3" }, created_at: at }];
    expect(changedFiles(undone)[0]!.edits).toHaveLength(2);
    // written anew: what was there before doesn't count
    expect(changedFiles([...events, ...ran("4", "create_file", { path: "a.py", content: "x" })])[0]!.edits).toEqual([{ removed: "", added: "x" }]);
    expect(changedFiles([...events, ...ran("5", "delete_file", { path: "a.py" }, "deleted")])[0]!.edits).toEqual([]);
  });

  it("show the edits of one change in each of its files", () => {
    const edits = [{ path: "a.py", old_text: "one", new_text: "1" }, { path: "./b.py", old_text: "x", new_text: "y" }, { path: "a.py", old_text: "two", new_text: "2" }];
    const [call, result] = ran("2", "edit_files", { edits });
    result!.payload = { ...result!.payload, affected_paths: [{ path: "a.py", change: "modified" }, { path: "b.py", change: "modified" }] } as NonNullable<typeof result>["payload"];
    const files = Object.fromEntries(changedFiles([...made, call!, result!]).map((f) => [f.path, f.edits]));
    expect(files["a.py"]).toEqual([{ removed: "", added: "one\ntwo\n" }, { removed: "one", added: "1" }, { removed: "two", added: "2" }]);
    expect(files["b.py"]).toEqual([{ removed: "x", added: "y" }]);
  });

  it("open as removed and added lines", async () => {
    const tools = { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent" as const, node_id: "n1", workspace: "C:\\lab", cloud_consent: true } };
    const { fake } = controller([agent("w", "Worker", { settings: tools, agent: { session_id: "s1", mode: "agent", status: "idle", last_error: null } })]);
    fake.route("GET /api/v1/agent/sessions/:id/events", [...edit("2", "one\ntwo", "ONE")].map((e, i) => ({ ...e, seq: i + 1 })));
    const user = await openBoard(fake);
    await user.click(within(await card("Worker")).getByText("Worker"));
    await user.click(screen.getByRole("tab", { name: "Files" }));
    const summary = await screen.findByLabelText("What changed in a.py");
    expect(summary).toHaveTextContent("What changed +1 -2");
    expect(summary.parentElement!.querySelector("pre")!.textContent).toBe("- one\n- two\n+ ONE\n");
  });
});

describe("an agent's state", () => {
  const done = agent("a", "A", { tasks: [task("t", "x", "y")] });
  it("follows the run, then the agent's own last work", () => {
    expect(agentState(agent("a", "A"), null).key).toBe("ready");
    expect(agentState(done, null).key).toBe("done");
    expect(agentState(done, run("running", { a: "waiting" })).key).toBe("waiting");
    expect(agentState(done, run("running", { a: "failed" })).key).toBe("failed");
    expect(agentState(done, run("failed", { a: "skipped" })).key).toBe("skipped");
    // asked something after the run
    const later = { ...done, tasks: [{ ...done.tasks[0]!, queued_at: "2026-12-23T10:00:00Z" }] };
    expect(agentState(later, run("failed", { a: "skipped" })).key).toBe("done");
    expect(agentState(agent("a", "A", { tasks: [task("t", "x", null, "running")] }), null).key).toBe("running");
  });

  it("names the last problem, not an older one", () => {
    expect(agentProblem(done, null)).toBeNull();
    const ended = run("failed", { a: "failed" });
    Object.assign(ended.steps["a"]!, { error: "Too many requests to this model.", finished_at: "2026-12-23T09:01:00Z" });
    const tried = (at: string, error: string) => agent("a", "A", { tasks: [{ ...task("t", "x", null, "failed"), queued_at: at, error }] });
    expect(agentProblem(tried("2026-12-23T09:00:30Z", "raw"), ended)).toEqual({ text: "Too many requests to this model.", again: true });
    expect(agentProblem(tried("2026-12-23T10:00:00Z", "The key is wrong"), ended)).toEqual({ text: "The key is wrong", again: false });
    expect(agentProblem(tried("2026-12-23T10:00:00Z", "The key is wrong"), null)).toEqual({ text: "The key is wrong", again: false });
    // while the others of the run still work, it can't be run again
    expect(agentProblem(tried("2026-12-23T09:00:30Z", "raw"), { ...ended, status: "running" })!.again).toBe(false);
  });
});

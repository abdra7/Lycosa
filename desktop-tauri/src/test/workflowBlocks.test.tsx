import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { agentProblem, agentState, answersFrom, type AgentRun, type BlockConfig, type BlockState, type WorkflowAgent } from "../api/agentWorkflows";
import { DEFAULT_CLI_SETTINGS } from "../api/cli";
import { blockProblem, blockSummary, inUnits, newBlock } from "../features/workflows/board/blocks";
import { BLOCK_H, layout, lines, SIDE_AT } from "../features/workflows/board/layout";
import { signedIn, type FakeTransport } from "./fakeTransport";
import { renderApp } from "./render";

const card = (id: string, name: string, more: Partial<WorkflowAgent> = {}): WorkflowAgent => ({
  id, workspace_id: "w1", name, archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null,
  created_at: "2026-12-24T08:00:00Z", purpose: null, color: null, depends_on: [], position: null, block: null, branches: {}, ...more,
});
const block = (config: BlockConfig, more: Partial<BlockState> = {}): BlockState => ({ type: config.type, config, result: null, next_run_at: null, token: null, ...more });
const IF: BlockConfig = { type: "if", field: "", test: "contains", value: "error" };
const HOOK = block({ type: "webhook", text: "Check this order", enabled: true }, { token: "t0k3n" });
const run = (steps: AgentRun["steps"], more: Partial<AgentRun> = {}): AgentRun => ({ id: "r1", workspace_id: "w1", input: "Go", status: "succeeded", error: null, started_at: "2026-12-24T09:00:00Z", finished_at: "2026-12-24T09:01:00Z", steps, ...more });
const step = (name: string, more: object = {}) => ({ name, status: "succeeded" as const, error: null, started_at: null, finished_at: null, ...more });

const START = card("hook", "New order", { block: HOOK });
const CHECK = card("check", "Check", { block: block(IF), depends_on: ["hook"] });
const FIX = card("fix", "Fix", { depends_on: ["check"], branches: { check: "yes" } });
const DONE = card("done", "Done", { depends_on: ["check"], branches: { check: "no" } });

function controller(agents: WorkflowAgent[], latest: AgentRun | null = null) {
  const state = { agents, run: latest };
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Orders", created_at: "" }])
    .route("GET /api/v1/cli/workspaces/:id/board", () => ({ ...state }))
    .route("GET /api/v1/cli/workspaces/:id/runs", () => (state.run ? [state.run] : []))
    .route("POST /api/v1/cli/workspaces/:id/sessions", (call: { body?: unknown }) => {
      const { block: config, ...rest } = call.body as { block?: BlockConfig; name: string };
      const made = card(`n${state.agents.length}`, rest.name, { ...rest, block: config ? block(config) : null });
      state.agents = [...state.agents, made];
      return made;
    })
    .route("PATCH /api/v1/cli/sessions/:id", (call: { body?: unknown }, [id]: string[]) => {
      const { block: config, ...rest } = call.body as { block?: BlockConfig };
      state.agents = state.agents.map((a) => (a.id === id ? { ...a, ...rest, ...(config && a.block ? { block: { ...a.block, config: hidden(config) } } : {}) } : a));
      return state.agents.find((a) => a.id === id);
    });
  return { fake, state };
}
const hidden = (config: BlockConfig): BlockConfig => (config.type === "http" ? { ...config, headers: config.headers.map((h) => ({ name: h.name, value: null })) } : config);
const openBoard = async (fake: FakeTransport) => {
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Workflows" }));
  return user;
};
const article = (name: string) => screen.findByRole("article", { name });

beforeEach(() => localStorage.clear());

describe("a block", () => {
  it("leaves from the side that leads to a card, with Yes on the left", () => {
    // "no" was made first: the lines still don't cross
    const items = [START, CHECK, DONE, FIX];
    const boxes = layout(items, new Set());
    const [check, fix, done] = ["check", "fix", "done"].map((id) => boxes.get(id)!);
    expect(check!.h).toBe(BLOCK_H);
    expect(fix!.x).toBeLessThan(done!.x);
    const from = (to: string) => Number(/^M([\d.-]+) /.exec(lines(items, boxes).find((l) => l.to === to)!.path)![1]);
    expect(from("fix")).toBeCloseTo(check!.x + check!.w * SIDE_AT.yes);
    expect(from("done")).toBeCloseTo(check!.x + check!.w * SIDE_AT.no);
  });

  it("lets an answer through an If", () => {
    const daily = card("daily", "Daily", { block: block(newBlock("schedule")) });
    const both = card("both", "Both", { depends_on: ["check", "daily", "fix"] });
    expect(answersFrom([START, CHECK, FIX, daily, both], both).map((a) => a.name)).toEqual(["New order", "Fix"]);
  });

  it("says what is missing before it is saved", () => {
    expect(blockProblem(IF)).toBeNull();
    expect(blockProblem({ ...IF, value: " " })).toMatch(/text to look for/);
    expect(blockProblem({ ...IF, test: "greater", value: "many" })).toMatch(/number/);
    expect(blockProblem({ ...IF, test: "empty", value: "" })).toBeNull();
    const http = { type: "http", method: "GET", url: "https://shop.example/x?q={{answer}}", headers: [{ name: "X-Key", value: null }], body: "" } as const;
    expect(blockProblem({ ...http, headers: [...http.headers] })).toBeNull();
    for (const url of ["shop.example", "ftp://a", "https://{{answer}}/", "https://"]) expect(blockProblem({ ...http, headers: [], url })).toMatch(/http/);
    expect(blockProblem({ ...http, headers: [{ name: "X Key", value: "1" }] })).toMatch(/not the name/);
    expect(blockProblem({ ...http, headers: [{ name: "X-Key", value: "" }] })).toMatch(/value of the header X-Key/);
    const daily = { type: "schedule", text: "Go", every_minutes: null, at: "09:00", days: [6, 0], enabled: true } as const;
    expect(blockProblem({ ...daily, days: [...daily.days] })).toBeNull();
    expect(blockProblem({ ...daily, days: [] })).toMatch(/day/);
    expect(blockProblem({ ...daily, days: [], at: null, every_minutes: 4 })).toMatch(/5 minutes/);
    expect(blockSummary({ ...daily, days: [...daily.days] })).toBe("Sun, Mon at 09:00");
    expect(blockSummary({ ...daily, days: [], at: null, every_minutes: 120 })).toBe("Every 2 hours");
    expect(blockSummary({ ...IF, field: "order.total", test: "greater", value: "100" })).toBe("order.total is more than 100");
    expect([inUnits(90), inUnits(1440)]).toEqual([{ count: 90, unit: "minutes" }, { count: 1, unit: "days" }]);
  });

  it("shows that it waits for its time, and why a card was passed by", () => {
    expect(agentState(START, null).label).toBe("On");
    expect(agentState({ ...START, block: { ...HOOK, config: { ...HOOK.config, enabled: false } as BlockConfig } }, null).label).toBe("Off");
    const passed = run({ check: step("Check", { took: "yes" }), done: { ...step("Done"), status: "skipped", off: true } });
    expect(agentProblem(DONE, passed)).toEqual({ text: "The last run took the other side.", again: false });
  });
});

describe("blocks on the board", () => {
  it("are added from the button in the head", async () => {
    const { fake } = controller([card("lead", "Lead")]);
    const user = await openBoard(fake);
    await user.click(await screen.findByRole("button", { name: "Add a node" }));
    // one button for agents and blocks, with the agent chosen first
    expect(screen.queryByRole("button", { name: "Create agent" })).toBe(within(screen.getByRole("dialog")).getByRole("button", { name: "Create agent" }));
    const dialog = screen.getByRole("dialog");
    expect(within(within(dialog).getByRole("group", { name: "What to add" })).getByRole("button", { name: "Agent" })).toHaveAttribute("aria-pressed", "true");
    await user.click(within(dialog).getByRole("button", { name: "Schedule" }));
    const add = within(dialog).getByRole("button", { name: "Add block" });
    expect(add).toBeDisabled();
    expect(within(dialog).queryByLabelText("Works after")).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("What should they do?"), "Write the report");
    await user.click(within(dialog).getByRole("button", { name: "Friday" }));
    await user.click(add);
    expect(await article("Schedule")).toHaveTextContent("Sun, Mon, Tue, Wed, Thu, Sat at 09:00");
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/sessions")[0]!.body).toMatchObject({
      name: "Schedule", depends_on: [], settings: DEFAULT_CLI_SETTINGS,
      block: { type: "schedule", text: "Write the report", every_minutes: null, at: "09:00", days: [0, 1, 2, 3, 5, 6], enabled: true },
    });
    expect(await screen.findByText("1 block")).toBeInTheDocument();
  });

  it("send the next card to the side it was added on, with a model from an agent before", async () => {
    const lead = card("lead", "Lead", { settings: { ...DEFAULT_CLI_SETTINGS, model: "gpt-x" } });
    const { fake } = controller([lead, { ...CHECK, depends_on: ["lead"] }]);
    const user = await openBoard(fake);
    fireEvent.click(within(await article("Check")).getByRole("button", { name: "Add a card after Check, when No" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByLabelText("Works after")).toHaveDisplayValue("Check: No");
    expect(within(dialog).queryByRole("button", { name: "Webhook" })).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Name"), "Writer");
    await user.click(within(dialog).getByRole("button", { name: "Create agent" }));
    await article("Writer");
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/sessions")[0]!.body).toMatchObject({ depends_on: ["check"], branches: { check: "no" }, settings: { model: "gpt-x" } });
  });

  it("change sides from the panel, and take nothing before a trigger", async () => {
    const { fake } = controller([START, CHECK, FIX, DONE]);
    const user = await openBoard(fake);
    fireEvent.click(within(await article("Check")).getByRole("button", { name: "Check" }));
    const panel = await screen.findByRole("complementary", { name: "Block: Check" });
    await user.selectOptions(within(panel).getByLabelText("From Check to Done, when"), "yes");
    expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/done")[0]!.body).toEqual({ branches: { check: "yes" } });
    fireEvent.click(within(await article("New order")).getByRole("button", { name: "New order" }));
    const start = await screen.findByRole("complementary", { name: "Block: New order" });
    expect(within(start).queryByText("Dependencies")).not.toBeInTheDocument();
  });

  it("keep the key of a web address to themselves", async () => {
    const call = card("call", "Call", { block: block({ type: "http", method: "GET", url: "https://shop.example/", headers: [{ name: "X-Key", value: null }], body: "" }, { result: { status: "succeeded", at: "2026-12-24T09:00:00Z", output: '{"total": 5}', error: null } }) });
    const { fake } = controller([call]);
    const user = await openBoard(fake);
    fireEvent.click(within(await article("Call")).getByRole("button", { name: "Call" }));
    const panel = await screen.findByRole("complementary", { name: "Block: Call" });
    expect(within(panel).getByText('{"total": 5}')).toBeInTheDocument();
    const [name, value] = [within(panel).getByLabelText("Name of header 1"), within(panel).getByLabelText("Value of header 1")];
    expect(name).toHaveAttribute("readonly");
    expect(value).toHaveValue("");
    expect(value).toHaveAttribute("placeholder", "Saved");
    // an edit of something else sends no value: the saved one stays
    await user.type(within(panel).getByLabelText("Address"), "orders");
    await user.click(within(panel).getByRole("button", { name: "Save" }));
    const saved = () => fake.apiCall("PATCH", "/api/v1/cli/sessions/call").at(-1)!.body;
    expect(saved()).toMatchObject({ block: { url: "https://shop.example/orders", headers: [{ name: "X-Key", value: null }] } });
    await user.type(within(panel).getByLabelText("Value of header 1"), "new-key");
    await user.click(within(panel).getByRole("button", { name: "Save" }));
    expect(saved()).toMatchObject({ block: { headers: [{ name: "X-Key", value: "new-key" }] } });
    await waitFor(() => expect(within(panel).getByLabelText("Value of header 1")).toHaveValue(""));
  });

  it("hide the address of a webhook, and make a new one after a question", async () => {
    const { fake, state } = controller([START]);
    fake.route("POST /api/v1/cli/sessions/:id/webhook", () => { state.agents = [{ ...START, block: { ...HOOK, token: "n3w" } }]; return state.agents[0]!.block; });
    const user = await openBoard(fake);
    fireEvent.click(within(await article("New order")).getByRole("button", { name: "New order" }));
    const panel = await screen.findByRole("complementary", { name: "Block: New order" });
    const address = within(panel).getByLabelText("Address");
    expect(address).toHaveTextContent("/api/v1/hooks/");
    expect(address).not.toHaveTextContent("t0k3n");
    await user.click(within(panel).getByRole("button", { name: "Show" }));
    expect(address).toHaveTextContent("/api/v1/hooks/t0k3n");
    await user.click(within(panel).getByRole("button", { name: "New address" }));
    expect(fake.apiCall("POST", "/api/v1/cli/sessions/hook/webhook")).toHaveLength(0);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "New address" }));
    await waitFor(() => expect(within(panel).getByLabelText("Address")).toHaveTextContent("n3w"));
  });

  it("warn about an agent that acts on what comes in without asking", async () => {
    const tools = (mode: "agent" | "autonomous") => ({ ...DEFAULT_CLI_SETTINGS, agent: { ...DEFAULT_CLI_SETTINGS.agent, mode, node_id: "n", workspace: "/x" } });
    const { fake, state } = controller([START, CHECK, { ...FIX, settings: tools("autonomous") }]);
    const user = await openBoard(fake);
    await user.click(within(await article("New order")).getByText("New order"));
    const panel = await screen.findByRole("complementary", { name: "Block: New order" });
    expect(within(panel).getByText(/Fix works in the mode Autonomous/)).toBeInTheDocument();
    state.agents = [START, CHECK, { ...FIX, settings: tools("agent") }];
    await waitFor(() => expect(within(panel).queryByText(/Autonomous/)).not.toBeInTheDocument(), { timeout: 4000 });
  });

  it("offer the text of the trigger for a run by hand, and count only agents", async () => {
    const { fake } = controller([START, CHECK, FIX, DONE]);
    const user = await openBoard(fake);
    await article("Check");
    await user.click(screen.getByRole("button", { name: "Run workflow" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByLabelText("What should they do?")).toHaveValue("Check this order");
    expect(dialog).toHaveTextContent("2 agents get this text");
  });

  it("say in the list of runs who started one and which way it went", async () => {
    const latest = run({ hook: step("New order"), check: step("Check", { took: "no" }), fix: { ...step("Fix"), status: "skipped", off: true } }, { started_by: "New order" });
    const { fake } = controller([START, CHECK, FIX], latest);
    const user = await openBoard(fake);
    await article("Check");
    await user.click(screen.getByRole("button", { name: /^Workflow: / }));
    await user.click(screen.getByRole("menuitem", { name: "Earlier runs…" }));
    const dialog = screen.getByRole("dialog");
    expect(await within(dialog).findByText("Started by New order")).toBeInTheDocument();
    expect(dialog).toHaveTextContent("NoCheck");
    expect(dialog).toHaveTextContent("The run took the other side.");
  });
});

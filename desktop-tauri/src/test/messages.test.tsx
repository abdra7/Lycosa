// A message in every chat (ADR-088): pasted texts, the user's own words formatted, code,
// diagrams, thinking, cost, and Run.
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import type { CostKind } from "../api/types";
import { costIn } from "../components/AnswerExtras";
import { harmless, lineOf } from "../components/drawDiagram";
import { signedIn, type FakeTransport } from "./fakeTransport";
import { openSteps, renderApp } from "./render";

const draw = vi.hoisted(() => vi.fn<(text: string, dark: boolean) => Promise<string>>());
vi.mock("../components/drawDiagram", async (real) => ({ ...(await real<typeof import("../components/drawDiagram")>()), drawn: draw }));
afterEach(() => draw.mockReset());

const NOW = "2027-01-01T03:00:00Z";
const LOG = "08:14 ERROR job 8\n".repeat(300);
const FOLDER = "C:\\Work\\reports";
const TOOLS = { ...DEFAULT_CLI_SETTINGS, llm_account_id: "a1", model: "m", agent: { mode: "agent" as const, node_id: "n1", workspace: FOLDER, cloud_consent: true } };
const session = (changes: Partial<CliSession> = {}): CliSession => ({ id: "s1", workspace_id: "w1", name: "Lab", archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, created_at: NOW, ...changes });
const task = (payload: object, result: object, more: object = {}) => ({ id: "t1", type: "general", status: "succeeded", payload, result, error: null, queued_at: NOW, finished_at: NOW, executions: [], ...more }) as unknown as CliSession["tasks"][number];
const INFO = { id: "a1", name: "pasted-text-1.txt", chars: 75_432, lines: 1_204 };

async function openCli(one: CliSession, more: (fake: FakeTransport) => unknown = () => {}): Promise<{ fake: FakeTransport; user: UserEvent }> {
  const fake = signedIn().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lab", created_at: NOW }]).route("GET /api/v1/cli/workspaces/:id/sessions", () => [one])
    .route("GET /api/v1/cli/attachments/:id", { ...INFO, text: LOG }).route("GET /api/v1/nodes", [{ id: "n1", name: "ABD-PC", status: "online", models: [] }]);
  more(fake);
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  await screen.findByRole("region", { name: one.name });
  return { fake, user };
}
const answer = (text: string, result: object = {}) => session({ tasks: [task({ prompt: "hello" }, { output: text, ...result })] });

describe("the box", () => {
  it("makes a long pasted text a file at its place, and sends its name there and its text beside", async () => {
    const { fake, user } = await openCli(session(), (f) => f.route("POST /api/v1/cli/sessions/:id/tasks", task({ prompt: "x" }, { output: "y" })));
    const box = screen.getByLabelText<HTMLTextAreaElement>("Command for Lab");
    await user.type(box, "Look: ");
    await user.paste(LOG);
    await user.type(box, " find it", { initialSelectionStart: box.value.length });
    expect(box.value).toMatch(/^Look: .*pasted.text.1\.txt.5.KB. find it$/);
    await user.click(screen.getByText(/pasted.text.1\.txt/, { selector: "u" }));
    const text = await screen.findByRole("dialog", { name: /pasted-text-1\.txt 5,400 characters · 301 lines/ });
    expect(within(text).getByText(/08:14 ERROR/).textContent).toBe(LOG);
    await user.click(within(text).getByRole("button", { name: "Close" }));
    await user.type(box, "{Shift>}{Enter}{/Shift}please{Enter}");
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/sessions/s1/tasks")[0]?.body).toEqual({ prompt: "Look: [pasted-text-1.txt] find it\nplease", attachments: [{ name: "pasted-text-1.txt", text: LOG }] }));
    expect(box).toHaveValue("");
  });

  it("leaves a short pasted text as text", async () => {
    const { user } = await openCli(session());
    await user.click(screen.getByLabelText("Command for Lab"));
    await user.paste("one\ntwo");
    expect(screen.getByLabelText("Command for Lab")).toHaveValue("one\ntwo");
  });

  it("takes the whole file with one Backspace", async () => {
    const { user } = await openCli(session());
    const box = screen.getByLabelText("Command for Lab");
    await user.type(box, "a ");
    await user.paste(LOG);
    await user.keyboard("{Backspace}");
    expect(box).toHaveValue("a ");
    expect(screen.queryByText(/pasted/)).toBeNull();
  });

  it("sends nothing and cuts nothing when it is too long", async () => {
    const { fake, user } = await openCli(session());
    await user.click(screen.getByLabelText("Command for Lab"));
    await user.paste("x".repeat(200_001));
    expect(screen.getByRole("alert")).toHaveTextContent(/^Too long: 200,0\d\d of 200,000 characters/);
    await user.keyboard("{Enter}");
    expect(screen.getByRole("button", { name: "Send to Lab" })).toBeDisabled();
    expect(fake.apiCalls.some((c) => c.method === "POST")).toBe(false);
  });

  it("is the same in a workflow: the card, the agent's chat and the Run window", async () => {
    const fake = signedIn().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Shop", created_at: NOW }]).route("GET /api/v1/cli/workspaces/:id/runs", [])
      .route("GET /api/v1/cli/workspaces/:id/board", { agents: [{ ...session({ id: "n1", name: "Planner" }), purpose: "", color: null, depends_on: [], position: null, block: null }], run: null })
      .route("POST /api/v1/cli/sessions/:id/tasks", task({ prompt: "x" }, { output: "y" })).route("POST /api/v1/cli/workspaces/:id/runs", {});
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Workflows" }));
    const sent = { attachments: [{ name: "pasted-text-1.txt", text: LOG }] };
    await user.click(await screen.findByLabelText("Prompt for Planner"));
    await user.paste(LOG);
    await user.keyboard("{Enter}");
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/sessions/n1/tasks")[0]?.body).toEqual({ prompt: "[pasted-text-1.txt]", ...sent }));
    await user.click(screen.getByRole("button", { name: "Run workflow" }));
    await user.click(screen.getByLabelText("What should they do?"));
    await user.paste(LOG);
    await user.keyboard("{Enter}plan");
    await user.click(screen.getByRole("button", { name: "Run" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/runs")[0]?.body).toEqual({ input: "[pasted-text-1.txt]\nplan", ...sent }));
  });
});

describe("the user's own message", () => {
  const own = (prompt: string) => session({ tasks: [task({ prompt, attachments: [INFO] }, { output: "fine" })] });

  it("is formatted with its line breaks, and its file opens with the text that was pasted", async () => {
    const { user } = await openCli(own("Look at [pasted-text-1.txt]: **now**\nsecond line\n\n- one\n- two"));
    expect((await screen.findByText("now")).tagName).toBe("STRONG");
    expect(screen.getByText(/second line/).textContent).toMatch(/now\nsecond line$/);
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["one", "two"]);
    await user.click(screen.getByRole("button", { name: "Open pasted-text-1.txt" }));
    expect((await screen.findByText(/08:14 ERROR/)).textContent).toBe(LOG);
    expect(screen.getByRole("dialog", { name: /75,432 characters · 1,204 lines/ })).toBeInTheDocument();
  });

  it("is copied as it was written, with the whole pasted text in its place", async () => {
    const { user } = await openCli(own("Look at [pasted-text-1.txt]: **now**"));
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    await user.click(await screen.findByRole("button", { name: "Copy your message" }));
    await waitFor(() => expect(write).toHaveBeenCalledWith(`Look at ${LOG}: **now**`));
  });

  it("keeps the file also where its name is inside code or would be read as a link", async () => {
    await openCli(own("```\n[pasted-text-1.txt]\n```"));
    expect(await screen.findByRole("button", { name: "Open pasted-text-1.txt" })).toBeInTheDocument();
  });
});

describe("what stands around an answer", () => {
  it("shows the thinking closed, and model, tokens and cost", async () => {
    const { user } = await openCli(answer("Done.", { model: "opus", thinking: { text: "First I **look**.", seconds: 12 }, spent: { model: "opus", prompt_tokens: 24_310, completion_tokens: 412, estimated: false, kind: "plan", cost: null } }));
    const thinking = (await screen.findByText("Thinking")).closest("details")!;
    expect(thinking.open).toBe(false);
    await user.click(screen.getByText("Thinking"));
    expect(within(thinking).getByText("look").tagName).toBe("STRONG");
    expect(screen.getByText("opus · 24,310 tokens in, 412 out · in your plan")).toBeInTheDocument();
  });

  it("joins an agent's last thoughts to its answer, and never writes $0.00 for what isn't known", async () => {
    const event = (seq: number, kind: string, payload: object) => ({ seq, kind, payload, created_at: NOW });
    await openCli(session({ settings: TOOLS, agent: { session_id: "g1", mode: "agent", status: "idle", last_error: null } }), (f) => f.route("GET /api/v1/agent/sessions/:id/events", [
      event(1, "user", { text: "go" }), event(2, "thinking", { text: "one" }), event(3, "tool_call", { tool: "list_files", arguments: {} }), event(4, "thinking", { text: "two" }),
      event(5, "assistant", { text: "Done.", spent: { model: "m", prompt_tokens: null, completion_tokens: null, estimated: false, kind: "unknown", cost: null } }),
    ]));
    expect(await screen.findAllByText("Thinking")).toHaveLength(1); // of the answer; the other one is a step
    await openSteps(screen.getByRole("log"));
    expect(screen.getAllByRole("button", { name: /^Thought/ })).toHaveLength(1);
    expect(screen.getByText("m · cost unknown")).toBeInTheDocument();
    expect(screen.queryByText(/\$0/)).toBeNull();
  });

  it("says where a cost comes from", () => {
    const say = (kind: CostKind, cost: number | null) => costIn({ kind, cost });
    expect([say("reported", 0.012), say("own", 0.013), say("list", 0.0139), say("list", 0.0000004), say("local", null), say("plan", 0.4), say("own", null), say("unknown", null)]).toEqual([
      "$0.012, billed by the provider", "$0.013 at your own price", "about $0.014 at the public price", "about less than $0.001 at the public price",
      "no bill, it ran on your own computer", "in your plan", "cost unknown", "cost unknown"]);
  });
});

describe("code in an answer", () => {
  it("has its language, its colors, a wrap button and a copy of exactly what was written", async () => {
    const code = "def f():\n    return 1 # <b>";
    const { user } = await openCli(answer(`\`\`\`py\n${code}\n\`\`\`\n\n\`\`\`\nplain\n\`\`\``));
    expect(await screen.findByText("Python")).toBeInTheDocument();
    expect(screen.getByText("Code")).toBeInTheDocument();
    expect((await screen.findByText("def")).className).toBe("hljs-keyword");
    const block = screen.getByText("def").closest("pre")!;
    expect(block.textContent).toBe(code);
    await user.click(screen.getAllByRole("button", { name: "Wrap long lines" })[0]!);
    expect(block).toHaveClass("wrap");
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    await user.click(screen.getAllByRole("button", { name: "Copy" })[0]!);
    expect(write).toHaveBeenCalledWith(code);
  });
});

describe("a diagram in an answer", () => {
  const FLOW = "flowchart LR\n  A --> B";

  it("is drawn, opens large, and is saved by the app", async () => {
    draw.mockResolvedValue('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 40"><path d="M0 0H9"/></svg>');
    const { fake, user } = await openCli(answer(`\`\`\`mermaid\n${FLOW}\n\`\`\``), (f) => f.on("save_diagram", true));
    expect((await screen.findByRole("img", { name: "Diagram" })).shadowRoot?.querySelector("path")).not.toBeNull();
    expect(draw).toHaveBeenCalledWith(FLOW, false);
    await user.click(screen.getByRole("button", { name: "Show it large" }));
    const large = screen.getByRole("dialog", { name: "Diagram" });
    await user.click(within(large).getByRole("button", { name: "Larger" }));
    expect(within(large).getByText("125%")).toBeInTheDocument();
    await user.click(within(large).getByRole("button", { name: "Save the diagram" }));
    await user.click(within(large).getByRole("menuitem", { name: "Save as SVG" }));
    await screen.findByText("Diagram saved");
    const { kind, base64 } = fake.called("save_diagram")[0]!.args as { kind: string; base64: string };
    expect([kind, atob(base64)]).toEqual(["svg", expect.stringMatching(/^<svg .*width="90" height="40"/)]);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows its text and says where the mistake is, and the message stays whole", async () => {
    draw.mockRejectedValue(new Error("Error at line 2: expected a name"));
    await openCli(answer(`before\n\n\`\`\`mermaid\n${FLOW}\n\`\`\`\n\nafter`));
    expect(await screen.findByText("This diagram has a mistake in line 2, so you see its text.")).toBeInTheDocument();
    expect(screen.getByText(/flowchart LR/).textContent).toBe(FLOW);
    expect(screen.getByText("after")).toBeInTheDocument();
    expect(lineOf("Parse error on line 7:\n…")).toBe("7");
    expect(lineOf(new Error("no idea"))).toBeNull();
  });

  it("can't do anything: no link, no picture, no script", () => {
    const clean = harmless('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><a xlink:href="https://evil.example"><text>words</text></a><image href="https://evil.example/x.png"/><script>1</script><foreignObject/></svg>');
    expect(clean).toContain("<text>words</text>");
    expect(clean).not.toMatch(/evil|<a|image|script|foreign/i);
  });
});

describe("Run", () => {
  const SHELL = "```powershell\nNew-Item -ItemType Directory report\n```\n\n```bash\nmkdir report\n```\n\n```python\nprint(1)\n```";
  const worker = (commands: object) => (f: FakeTransport) => f.route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: [FOLDER], tools: [], commands }).route("POST /api/v1/cli/sessions/:id/agent/commands", session({ settings: TOOLS }));
  const chat = () => ({ ...answer(SHELL), settings: TOOLS });

  it("is there for the shell of the computer only, and asks with the whole command, folder and computer", async () => {
    const { fake, user } = await openCli(chat(), worker({ available: true, shell: "powershell" }));
    await user.click(await screen.findByRole("button", { name: "Run" })); // one of three blocks
    const asks = screen.getByRole("dialog", { name: "Run this command?" });
    expect(asks).toHaveTextContent("New-Item -ItemType Directory report");
    expect(asks).toHaveTextContent(FOLDER);
    expect(asks).toHaveTextContent("ABD-PC");
    await user.click(within(asks).getByRole("button", { name: "Don't run" }));
    expect(fake.apiCalls.some((c) => c.method === "POST")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Run" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Run" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/sessions/s1/agent/commands")[0]?.body).toEqual({ command: "New-Item -ItemType Directory report" }));
  });

  it.each([["commands are off", chat, { available: false }], ["the chat has no folder", () => answer(SHELL), { available: true, shell: "powershell" }]])("isn't there when %s", async (_why, one, commands) => {
    await openCli(one(), worker(commands));
    expect(await screen.findByText("PowerShell")).toBeInTheDocument();
    await act(async () => { await new Promise((done) => setTimeout(done, 30)); });
    expect(screen.queryByRole("button", { name: "Run" })).toBeNull();
  });
});

it("a click beside the menu of a diagram closes it", async () => {
  draw.mockResolvedValue('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 4"/>');
  const { user } = await openCli(answer("```mermaid\npie\n```"));
  await user.click(await screen.findByRole("button", { name: "Save the diagram" }));
  fireEvent.mouseDown(document.body);
  expect(screen.queryByRole("menu")).toBeNull();
});

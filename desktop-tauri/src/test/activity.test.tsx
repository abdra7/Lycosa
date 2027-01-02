// The steps of an agent in one line (Sprint 26, A2), in every chat.
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import type { AgentEvent } from "../api/types";
import { duration, partsOf, sinceOf, stepsOf, sumOf } from "../features/tasks/steps";
import { signedIn } from "./fakeTransport";
import { openSteps, renderApp } from "./render";

const START = Date.parse("2027-01-01T10:00:00Z");
let seq = 0;
const ev = (second: number, kind: string, payload: Record<string, unknown> = {}): AgentEvent => ({ seq: ++seq, kind, payload, created_at: new Date(START + second * 1000).toISOString() });
const call = (from: number, to: number | null, tool: string, args: object = {}, result: object = {}) => {
  const call_id = `c${++seq}`;
  return [ev(from, "tool_call", { call_id, tool, arguments: args }), ...(to === null ? [] : [ev(to, "tool_result", { call_id, tool, status: "succeeded", affected_paths: [], ...result })])];
};
const ran = (from: number, to: number, command: string, exit_code = 0) => call(from, to, "run_command", { command }, { command: { exit_code, output: "" } });
const none = new Set<string>();
const at = START / 1000;
const titles = (events: AgentEvent[], live = false) => stepsOf(events, at, live).map((s) => s.title);

describe("what it did, put together", () => {
  it("counts files once, and says it in one line", () => {
    const all = [...call(0, 1, "read_file", { path: "a" }), ...call(1, 2, "read_file", { path: "a" }), ...call(2, 3, "read_document", { path: "b.pdf" }),
      ...call(3, 4, "edit_files", {}, { affected_paths: [{ path: "a" }, { path: "c" }] }), ...ran(4, 9, "npm test"), ...ran(9, 12, "npm run build")];
    expect(sumOf(all, at)).toEqual({ text: "Read 2 files, edited 2 files, ran 2 commands", failed: 0 });
    expect(stepsOf(all, at, false).map((s) => [s.title, s.seconds])).toEqual([["Read 2 files", 3], ["Edited 2 files", 1], ["Ran 2 commands", 8]]);
  });

  it("a command that failed stands by itself and is counted, also with exit 1", () => {
    const all = [...ran(0, 1, "a"), ...ran(1, 2, "b", 1), ...ran(2, 3, "c"), ...call(3, 4, "read_file", { path: "x" }, { status: "failed", error: "No such file\nmore" })];
    expect(titles(all)).toEqual(["Ran a command", "A command failed: exit 1", "Ran a command", "Reading a file failed: No such file"]);
    expect(sumOf(all, at)).toEqual({ text: "Ran 3 commands", failed: 2 });
  });

  it("calls that ran beside each other find their own results", () => {
    const [a, ra] = call(0, 5, "read_file", { path: "a" }) as [AgentEvent, AgentEvent];
    const [b, rb] = call(0, 1, "search_content", { query: "q" }, { status: "failed", error: "slow" }) as [AgentEvent, AgentEvent];
    expect(stepsOf([a, b, rb, ra], at, false).map((s) => [s.title, s.state, s.seconds])).toEqual([["Read a file", "done", 5], ["Searching the files failed: slow", "failed", 1]]);
  });

  it("answers, questions, faults and an open card are never folded; a decided one is", () => {
    const card = ev(3, "approval_requested", { approval_id: "p", call_id: "x", tool: "run_command", arguments: { command: "rm" } });
    const all = [ev(0, "user"), ...ran(1, 2, "a"), card, ev(9, "error", { message: "no" }), ev(10, "question"), ...ran(11, 12, "b"), ev(13, "assistant"), ev(14, "finish")];
    const shape = (decided: Set<string>) => partsOf(all, decided).map((p) => (p.kind === "steps" ? p.events.length : p.event.kind));
    expect(shape(none)).toEqual(["user", 2, "approval_requested", "error", "question", 2, "assistant"]);
    expect(shape(new Set(["p"]))).toEqual(["user", 3, "error", "question", 2, "assistant"]);
  });

  it("says a no, and doesn't count the time that it waited for the user", () => {
    const asked = ev(2, "approval_requested", { approval_id: "p", call_id: "x", tool: "delete_file", arguments: { path: "a" } });
    const all = [...ran(0, 2, "a"), asked, ev(62, "approval_decided", { approval_id: "p", call_id: "x", decision: "rejected" })];
    expect(sumOf(all, at).text).toBe("Ran a command, you said no");
    expect(titles(all)).toEqual(["Ran a command", "Deleting: you said no"]);
    expect(sinceOf(all, at, at + 70)).toBe(10);
  });

  it("knows what runs now, and what was stopped", () => {
    const all = call(5, null, "run_command", { command: "npm test" });
    expect(stepsOf(all, at, true).map((s) => [s.title, s.state])).toEqual([["Running a command", "running"]]);
    expect(titles(all)).toEqual(["Running a command: stopped"]);
    expect([4.4, 80, 7_500].map(duration)).toEqual(["4s", "1m 20s", "2h 5m"]);
  });
});

describe("in the chat", () => {
  afterEach(() => vi.useRealTimers());
  const settings = { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent" as const, node_id: "n1", workspace: "/lab", cloud_consent: false } };
  const session = (status: NonNullable<CliSession["agent"]>["status"]): CliSession => ({ id: "s1", workspace_id: "w1", name: "Lab", archived: false, node_id: null, settings, tasks: [], agent: { session_id: "g1", mode: "agent", status, last_error: null }, created_at: new Date(START).toISOString() });
  const open = async (status: NonNullable<CliSession["agent"]>["status"], events: AgentEvent[]) => {
    const fake = signedIn().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lab", created_at: "" }]).route("GET /api/v1/cli/workspaces/:id/sessions", [session(status)]).route("GET /api/v1/agent/sessions/:id/events", events)
      .route("POST /api/v1/agent/sessions/:id/rollback", {});
    renderApp(fake);
    const user = userEvent.setup(vi.isFakeTimers() ? { advanceTimers: vi.advanceTimersByTime } : {});
    await user.click(await screen.findByRole("button", { name: "CLI" }));
    return { fake, user, log: await screen.findByRole("log", { name: "Transcript for Lab" }) };
  };

  it("shows what it does now and for how long, and the steps after a click", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, now: START + 80_000 });
    const { user, log } = await open("running", [ev(0, "user", { text: "go" }), ...call(1, 3, "read_file", { path: "a" }), ...call(24, null, "run_command", { command: "npm test" })]);
    const line = await within(log).findByRole("button", { name: "Running a command" }); // the time isn't read out every second
    expect(line).toHaveTextContent("1m 20s");
    act(() => void vi.advanceTimersByTime(5_000));
    expect(line).toHaveTextContent("1m 25s");
    expect(within(log).queryByText("Read a file")).toBeNull();
    await user.click(line);
    await user.click(within(log).getAllByRole("button", { name: "Running a command" })[1]!);
    expect(within(log).getByText("$ npm test")).toBeInTheDocument();
    expect(within(log).getByRole("button", { name: "Read a file" })).toHaveAttribute("aria-expanded", "false");
  });

  it("takes one change back in its row, and says that it was", async () => {
    const edit = call(1, 2, "edit_file", { path: "a" }, { affected_paths: [{ path: "a", change: "modified" }], checkpoint_id: "k1" });
    const { user, fake, log } = await open("idle", [ev(0, "user", { text: "go" }), ...edit, ev(3, "assistant", { text: "Done." })]);
    await user.click(await within(log).findByRole("button", { name: "Edited a file" }));
    await user.click(within(log).getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/agent/sessions/g1/rollback")[0]?.body).toEqual({ checkpoint_id: "k1" }));
  });

  it("a change that was taken back has no Undo any more", async () => {
    const edit = call(1, 2, "edit_file", { path: "a" }, { affected_paths: [{ path: "a", change: "modified" }], checkpoint_id: "k1" });
    const { log } = await open("idle", [...edit, ev(3, "rollback", { checkpoint_id: "k1", outcome: { restored: ["a"] } })]);
    await openSteps(log);
    expect(within(log).getByText("Undone")).toBeInTheDocument();
    expect(within(log).queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("waits for the user below its card", async () => {
    const { log } = await open("awaiting_approval", [ev(0, "user", { text: "go" }), ...ran(1, 2, "ls"), ev(3, "approval_requested", { approval_id: "p", tool: "run_command", arguments: { command: "rm x" }, risk: "command", suggestions: [] })]);
    expect(await within(log).findByText("Waits for you")).toBeInTheDocument();
    expect(within(log).getByRole("button", { name: "Ran a command" })).toBeInTheDocument();
    expect(within(log).getByRole("button", { name: "Yes" })).toBeEnabled();
  });
});

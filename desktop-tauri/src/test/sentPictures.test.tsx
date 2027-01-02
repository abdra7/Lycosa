// Pictures in a message, and drawing on them (ADR-090), in every chat; and a page with a fault.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import { freeName, typeOf } from "../components/message/picture";
import { forgetStash } from "../components/message/stash";
import { KnowledgeScreen } from "../features/knowledge/KnowledgeScreen";
import { signedIn, type FakeTransport } from "./fakeTransport";
import { renderApp } from "./render";

vi.mock("../features/knowledge/KnowledgeScreen", () => ({ KnowledgeScreen: vi.fn(() => null) }));

const NOW = "2027-01-01T03:00:00Z";
const PNG = "\x89PNG\r\n\x1a\n";
const file = (name: string, content = PNG) => new File([Uint8Array.from(content, (c) => c.charCodeAt(0))], name, { type: "image/png" });
const session = (changes: Partial<CliSession> = {}): CliSession => ({ id: "s1", workspace_id: "w1", name: "Lab", archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, created_at: NOW, ...changes });
const task = (payload: object, result: object = { output: "y" }) => ({ id: "t1", type: "general", status: "succeeded", payload, result, error: null, queued_at: NOW, finished_at: NOW, executions: [] }) as unknown as CliSession["tasks"][number];

// jsdom draws nothing: what was drawn is a list of words, and it becomes the picture's bytes
const drawn = vi.hoisted(() => ({ words: [] as string[] }));
beforeEach(() => {
  forgetStash();
  drawn.words = [];
  const on = new Proxy({} as Record<string, unknown>, { get: (kept, name: string) => kept[name] ?? (() => { drawn.words.push(name); }), set: (kept, name: string, value) => { kept[name] = value; return true; } });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(on as never);
  let made = 0;
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((done) => done(new Blob([Uint8Array.from(PNG, (c) => c.charCodeAt(0)), `picture ${++made}`])));
  vi.stubGlobal("createImageBitmap", () => Promise.resolve({ width: 800, height: 600, close: () => {} }));
  vi.stubGlobal("Image", class { naturalWidth = 800; naturalHeight = 600; onload = () => {}; set src(_: string) { setTimeout(() => this.onload()); } });
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });
const b64 = (n: number) => btoa(`${PNG}picture ${n}`);

async function openCli(one = session(), more: (f: FakeTransport) => unknown = () => {}) {
  const fake = signedIn().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lab", created_at: NOW }]).route("GET /api/v1/cli/workspaces/:id/sessions", () => [one]).route("POST /api/v1/cli/sessions/:id/tasks", task({ prompt: "x" }));
  more(fake);
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  const box = await screen.findByLabelText<HTMLTextAreaElement>("Command for Lab");
  return { fake, user, box, choose: (...files: File[]) => user.upload(box.closest("form")!.querySelector<HTMLInputElement>("input[type=file]")!, files) };
}
const sent = (fake: FakeTransport) => fake.apiCall("POST", "/api/v1/cli/sessions/s1/tasks").map((c) => c.body);

describe("a picture in the box", () => {
  it("comes from the clip, Ctrl + V or a dropped file, and goes with its X", async () => {
    const { fake, box, user, choose } = await openCli();
    await choose(file("screen.png"));
    await screen.findByRole("button", { name: "Open screen.png" });
    fireEvent.paste(box, { clipboardData: { files: [file("image.png")], getData: () => "" } });
    await screen.findByRole("button", { name: "Open image.png" });
    const form = box.closest("form")!;
    fireEvent.dragOver(form, { dataTransfer: { types: ["Files"] } });
    expect(screen.getByText("Drop the picture here")).toBeInTheDocument();
    fireEvent.drop(form, { dataTransfer: { types: ["Files"], files: [file("screen.png")] } });
    await screen.findByRole("button", { name: "Open screen-2.png" });
    expect(screen.queryByText("Drop the picture here")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Take image.png out" }));
    await user.type(box, "Why is it blue?{Enter}");
    await waitFor(() => expect(sent(fake)).toEqual([{ prompt: "Why is it blue?", attachments: [{ name: "screen.png", data: b64(1) }, { name: "screen-2.png", data: b64(3) }] }]));
    expect(within(form).queryByRole("button", { name: /^Open/ })).not.toBeInTheDocument();
  });

  it("is a message without a word too", async () => {
    const { fake, box, user, choose } = await openCli();
    await choose(file("screen.png"));
    await screen.findByRole("button", { name: "Open screen.png" });
    await user.type(box, "{Enter}");
    await waitFor(() => expect(sent(fake)).toEqual([{ prompt: "[screen.png]", attachments: [{ name: "screen.png", data: b64(1) }] }]));
  });

  it("is refused in words when it is none, or the ninth", async () => {
    const { choose } = await openCli();
    await choose(file("notes.png", "only text"));
    expect(await screen.findByText("notes.png isn't a PNG, JPEG, GIF or WebP picture")).toBeInTheDocument();
    await choose(...Array.from({ length: 9 }, (_, i) => file(`${i}.png`)));
    expect(await screen.findByText("A message can have 8 pictures")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Open \d\.png/ })).toHaveLength(8);
  });

  it("isn't sent to a model that can't see, and it is said who gets it", async () => {
    let readers = [{ name: "Lab", sees: false as boolean | null, goes_to: null as string | null }];
    const { fake, box, user, choose } = await openCli(undefined, (f) => f.route("GET /api/v1/cli/picture-readers/:id", () => readers));
    await user.type(box, "What is it?");
    await choose(file("screen.png"));
    expect(await screen.findByText("This model can't see pictures. Choose another model, or take the picture out.")).toBeInTheDocument();
    await user.type(box, "{Enter}");
    expect(screen.getByRole("button", { name: "Send to Lab" })).toBeDisabled();
    expect(sent(fake)).toEqual([]);
    readers = [{ name: "One", sees: null, goes_to: "OpenAI" }, { name: "Two", sees: false, goes_to: null }];
    expect(await screen.findByText("Two can't see pictures. The picture goes to OpenAI.", {}, { timeout: 7_000 })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send to Lab" })).toBeEnabled();
  }, 15_000);

  it("is asked of the bot itself in a new chat, which isn't there before its first message", async () => {
    const bot = { id: "b1", name: "Support", description: "", icon: "chat", color: null, instructions: "", settings: DEFAULT_CLI_SETTINGS, node_id: null, stopped: false, created_at: NOW, chat_count: 0, last_chat: null };
    renderApp(signedIn().route("GET /api/v1/bots", [bot]).route("GET /api/v1/bots/b1", { bot, chats: [] }).route("GET /api/v1/cli/picture-readers/b1", [{ name: "Support", sees: false, goes_to: null }]));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Bots" }));
    await user.click(within(await screen.findByRole("article", { name: "Support" })).getByRole("button", { name: "Support" }));
    const box = await screen.findByLabelText("Message to Support");
    await user.upload(box.closest("form")!.querySelector<HTMLInputElement>("input[type=file]")!, file("screen.png"));
    expect(await screen.findByText(/^This model can't see pictures/)).toBeInTheDocument();
  });

  it("is put aside and comes back with its text", async () => {
    const { box, user, choose } = await openCli();
    await choose(file("screen.png"));
    await screen.findByRole("button", { name: "Open screen.png" });
    await user.type(box, "{Control>}[KeyS]{/Control}");
    expect(screen.queryByRole("button", { name: "Open screen.png" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Stash 1" }));
    await user.click(screen.getByRole("button", { name: /^screen\.png/ }));
    expect(await screen.findByRole("button", { name: "Open screen.png" })).toBeInTheDocument();
  });
});

describe("drawing on a picture", () => {
  const draw = (sheet: Element, from: [number, number], to: [number, number]) => {
    vi.spyOn(sheet, "getBoundingClientRect").mockReturnValue({ left: 0, top: 0, width: 400, height: 300 } as DOMRect);
    (sheet as HTMLCanvasElement).setPointerCapture = () => {};
    const pointer = { pointerId: 1, button: 0 };
    fireEvent.pointerDown(sheet, { ...pointer, clientX: from[0], clientY: from[1] });
    fireEvent.pointerMove(sheet, { ...pointer, clientX: to[0], clientY: to[1] });
    fireEvent.pointerUp(sheet, pointer);
  };
  const openEditor = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole("button", { name: "Open screen.png" }));
    await user.click(screen.getByRole("button", { name: "Draw on it" }));
    const editor = screen.getByRole("dialog", { name: "Draw on screen.png" });
    const picture = within(editor).getByAltText<HTMLImageElement>("screen.png");
    Object.defineProperties(picture, { naturalWidth: { value: 800 }, naturalHeight: { value: 600 } });
    fireEvent.load(picture);
    return { editor: within(editor), sheet: editor.querySelector("canvas")!, picture };
  };

  it("puts the marks into the same picture, and the original stays until it is sent", async () => {
    const { fake, box, user, choose } = await openCli();
    await choose(file("screen.png"));
    const first = await openEditor(user);
    let editor = first.editor;
    await user.click(editor.getByRole("button", { name: "Circle" }));
    draw(first.sheet, [10, 10], [110, 60]);
    await user.click(editor.getByRole("button", { name: "Box" }));
    draw(first.sheet, [10, 10], [60, 60]);
    await user.click(editor.getByRole("button", { name: "Undo" }));
    await user.click(editor.getByRole("button", { name: "Done" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /^Draw/ })).not.toBeInTheDocument());
    expect(drawn.words.filter((w) => w === "ellipse").length).toBeGreaterThan(1);
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.getAllByRole("button", { name: /^Open / })).toHaveLength(1); // no second one
    // again: the marks are still marks, over the picture as it was
    ({ editor } = await openEditor(user));
    expect(editor.getByAltText<HTMLImageElement>("screen.png").src).toContain(b64(1));
    await user.click(editor.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Close" }));
    await user.type(box, "Here{Enter}");
    await waitFor(() => expect(sent(fake)).toEqual([{ prompt: "Here", attachments: [{ name: "screen.png", data: b64(2) }] }]));
  });

  it("Original takes all marks away", async () => {
    const { fake, box, user, choose } = await openCli();
    await choose(file("screen.png"));
    const { sheet } = await openEditor(user);
    draw(sheet, [10, 10], [60, 60]);
    await user.click(screen.getByRole("button", { name: "Done" }));
    await user.click(await screen.findByRole("button", { name: "Draw on it" }));
    await user.click(screen.getByRole("button", { name: "Original" }));
    await user.click(screen.getByRole("button", { name: "Done" }));
    await user.click(await screen.findByRole("button", { name: "Close" }));
    await user.type(box, "Here{Enter}");
    await waitFor(() => expect(sent(fake)[0]).toMatchObject({ attachments: [{ data: b64(1) }] }));
  });
});

describe("a picture that was sent", () => {
  const INFO = [{ id: "p1", name: "one.png", chars: 0, lines: 0, media_type: "image/png", size: 9 }, { id: "p2", name: "two.png", chars: 0, lines: 0, media_type: "image/png", size: 9 }];

  it("stands in the message, and a click shows it large with the next one", async () => {
    const one = session({ tasks: [task({ prompt: "[one.png] [two.png]", attachments: INFO }, { output: "A blue one.", blind: true })] });
    const { fake, user } = await openCli(one, (f) => f.route("GET /api/v1/cli/attachments/:id", { text: "", data: b64(7) }));
    await user.click(await screen.findByRole("button", { name: "Open one.png" }));
    const view = screen.getByRole("dialog", { name: "one.png" });
    expect(within(view).getByText(/1 of 2/)).toBeInTheDocument();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("dialog", { name: "two.png" })).toBeInTheDocument();
    expect(fake.apiCall("GET", "/api/v1/cli/attachments/p2")).toHaveLength(1);
    expect(screen.queryByText("[one.png]", { exact: false })).not.toBeInTheDocument(); // its text is only the names
    expect(screen.getByText("This model can't see pictures: it answered without them.")).toBeInTheDocument();
  });
});

describe("names and kinds", () => {
  it("finds a free name, and looks at the bytes and not at the name", () => {
    expect(freeName("a[1].png", [])).toBe("a1.png");
    expect(freeName("a.png", ["a.png", "a-2.png"])).toBe("a-3.png");
    expect(freeName("", ["picture.png"])).toBe("picture-2.png");
    expect([b64(1), btoa("\xff\xd8\xff"), btoa("GIF89a"), btoa("RIFF1234WEBP"), btoa("<svg>")].map(typeOf)).toEqual(["image/png", "image/jpeg", "image/gif", "image/webp", null]);
  });
});

describe("the window of a picture", () => {
  it("stays dark when drawing begins and ends, and comes softly only the first time", async () => {
    const { user, choose } = await openCli();
    await choose(file("screen.png"));
    const small = await screen.findByRole("button", { name: "Open screen.png" });
    await user.click(small);
    expect(screen.getByRole("dialog", { name: "screen.png" })).not.toHaveClass("still");
    for (const end of ["Cancel", "Done"]) {
      await user.click(screen.getByRole("button", { name: "Draw on it" }));
      expect(screen.getByRole("dialog", { name: "Draw on screen.png" })).toHaveClass("still");
      await user.click(screen.getByRole("button", { name: end }));
      expect(await screen.findByRole("dialog", { name: "screen.png" })).toHaveClass("still");
    }
    await user.click(screen.getByRole("button", { name: "Close" }));
    await user.click(screen.getByRole("button", { name: "Open screen.png" }));
    expect(screen.getByRole("dialog", { name: "screen.png" })).not.toHaveClass("still");
  });
});

describe("a page with a fault", () => {
  it("says so in its place, and the menu and the other pages go on", async () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
    let broken = true;
    vi.mocked(KnowledgeScreen).mockImplementation(() => { if (broken) throw new Error("null is not an object"); return <p>All is well</p>; });
    const fake = signedIn().route("GET /api/v1/bots", []).route("GET /api/v1/bots/groups", []);
    renderApp(fake);
    const user = userEvent.setup();
    const wrote = vi.spyOn(navigator.clipboard, "writeText");
    await user.click(await screen.findByRole("button", { name: "Knowledge" }));
    expect(await screen.findByRole("heading", { name: "This page has a fault" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Copy the details" }));
    expect(wrote.mock.calls[0]![0]).toMatch(/page knowledge[^]*null is not an object/);
    await user.click(screen.getByRole("button", { name: "Bots" }));
    expect(screen.queryByText("This page has a fault")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Knowledge" }));
    broken = false;
    await user.click(await screen.findByRole("button", { name: "Load again" }));
    expect(await screen.findByText("All is well")).toBeInTheDocument();
    expect(quiet).toHaveBeenCalled();
  });
});

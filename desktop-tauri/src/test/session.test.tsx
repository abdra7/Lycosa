import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { ADMIN, FakeTransport, STANDALONE_OFF, apiError, session, signedIn } from "./fakeTransport";
import { recommendations } from "./hwFixtures";
import { renderApp } from "./render";

const firstRun = () =>
  new FakeTransport()
    .on("session_restore", { session: { profiles: [], activeId: null, keychainPersistent: true }, principal: null, unreachable: false })
    .on("app_info", { version: "0.5.0", os: "windows", standaloneAvailable: true })
    .on("standalone_status", STANDALONE_OFF);

const HERE = { id: "l", name: "This computer", baseUrl: "http://127.0.0.1:18000", kind: "local", signedIn: true };
const elsewhere = async () => userEvent.setup().click(await screen.findByRole("button", { name: "Use another computer" }));

describe("session-driven root (start or connection → shell)", () => {
  beforeEach(() => localStorage.clear());

  it("starts on this computer by itself, and another one is a small line", async () => {
    const fake = firstRun();
    renderApp(fake);
    await waitFor(() => expect(fake.called("standalone_enable")).toHaveLength(1));
    expect(screen.queryByText("Connect to a controller")).toBeNull();
    await elsewhere();
    expect(screen.getByLabelText("Controller URL")).toHaveValue("http://localhost:8000");
  });

  it("starts nothing here for the Lycosa of another computer, also at the next start", async () => {
    const fake = firstRun();
    fake.on("standalone_enable", () => { fake.emit("lycosa://standalone", { ...STANDALONE_OFF, phase: "starting", enabled: true }); });
    const first = renderApp(fake);
    await elsewhere();
    expect(fake.called("standalone_disable")).toHaveLength(1);
    first.unmount();
    const again = firstRun();
    renderApp(again);
    expect(await screen.findByText("Connect to a controller")).toBeInTheDocument();
    expect(again.called("standalone_enable")).toHaveLength(0);
    await userEvent.setup().click(screen.getByRole("button", { name: "Use this computer" }));
    await waitFor(() => expect(again.called("standalone_enable")).toHaveLength(1));
  });

  it("validates the connection form before calling the controller", async () => {
    const fake = firstRun();
    renderApp(fake);
    const user = userEvent.setup();
    await elsewhere();
    await user.clear(await screen.findByLabelText("Controller URL"));
    await user.type(screen.getByLabelText("Controller URL"), "not-a-url");
    await user.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByText("Enter a valid URL like http://host:8000")).toBeInTheDocument();
    expect(screen.getByText("Email is required")).toBeInTheDocument();
    expect(fake.called("session_add_profile")).toHaveLength(0);
  });

  it("connects, signs in and opens the shell", async () => {
    const fake = firstRun()
      .on("session_add_profile", ADMIN)
      .on("session_state", session().session)
      .route("GET /api/v1/nodes", []);
    renderApp(fake);
    const user = userEvent.setup();
    await elsewhere();
    await user.type(await screen.findByLabelText("Email"), "admin@lycosa.local");
    await user.type(screen.getByLabelText("Password"), "pw");
    await user.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByRole("heading", { name: "Nodes", level: 1 })).toBeInTheDocument();
    expect(fake.called("session_add_profile")[0]!.args).toMatchObject({ baseUrl: "http://localhost:8000", email: "admin@lycosa.local", password: "pw" });
  });

  it("shows the controller's error on a failed connection", async () => {
    const fake = firstRun().on("session_add_profile", () => {
      throw apiError(401, "Invalid email or password");
    });
    renderApp(fake);
    const user = userEvent.setup();
    await elsewhere();
    await user.type(await screen.findByLabelText("Email"), "a@b.c");
    await user.type(screen.getByLabelText("Password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password");
  });

  it("runs the controller on this computer, shows how far it is, and signs in", async () => {
    const fake = firstRun()
      .on("standalone_sign_in", ADMIN)
      .on("session_state", session({ profiles: [HERE] }).session)
      .route("GET /api/v1/nodes", []);
    renderApp(fake);
    await waitFor(() => expect(fake.called("standalone_enable")).toHaveLength(1));
    const web = document.querySelector(".waiting-web");
    act(() => fake.emit("lycosa://standalone", { ...STANDALONE_OFF, phase: "starting", enabled: true, stage: "Applying database migrations", progress: 60 }));
    expect(await screen.findByText("Applying database migrations")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Starting Lycosa" })).toHaveAttribute("aria-valuenow", "60");
    expect(document.querySelector(".waiting-web")).toBe(web); // the same web, it doesn't begin again
    act(() => fake.emit("lycosa://standalone", { ...STANDALONE_OFF, phase: "running", enabled: true, apiUrl: HERE.baseUrl }));
    expect(await screen.findByRole("heading", { name: "Nodes", level: 1 })).toBeInTheDocument();
    expect(fake.called("standalone_sign_in")).toHaveLength(1);
  });

  it("says why it didn't start, and tries again", async () => {
    const fake = firstRun();
    renderApp(fake);
    await waitFor(() => expect(fake.called("standalone_enable")).toHaveLength(1));
    act(() => fake.emit("lycosa://standalone", { ...STANDALONE_OFF, phase: "error", enabled: true, message: "no free local port" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("no free local port");
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(fake.called("standalone_enable")).toHaveLength(2);
  });

  it("doesn't start again what the user stopped", async () => {
    const fake = signedIn().on("session_restore", session({ principal: null, profiles: [HERE], unreachable: true })).on("standalone_status", { ...STANDALONE_OFF, phase: "running", enabled: true }).on("standalone_sign_in", () => new Promise(() => {}));
    renderApp(fake);
    await screen.findByText("Signing in");
    act(() => fake.emit("lycosa://standalone", STANDALONE_OFF));
    expect(await screen.findByText("Lycosa is stopped on this computer.")).toBeInTheDocument();
    expect(fake.called("standalone_enable")).toHaveLength(0);
    await userEvent.setup().click(screen.getByRole("button", { name: "Start" }));
    expect(fake.called("standalone_enable")).toHaveLength(1);
  });

  it("shows the page to sign in when it doesn't work by itself", async () => {
    const fake = signedIn().on("session_restore", session({ principal: null, profiles: [HERE] })).on("standalone_status", { ...STANDALONE_OFF, phase: "running", enabled: true })
      .on("standalone_sign_in", () => { throw apiError(401, "Invalid email or password"); });
    renderApp(fake);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Invalid email or password");
  });

  it("a saved profile without a session opens sign-in; signing in opens the shell", async () => {
    const fake = signedIn()
      .on("session_restore", session({ principal: null }))
      .on("session_login", ADMIN);
    renderApp(fake);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByText("Home lab — http://10.0.0.5:8000")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Email"), "admin@lycosa.local");
    await user.type(screen.getByLabelText("Password"), "pw");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Nodes", level: 1 })).toBeInTheDocument();
  });

  it("offers a retry when the saved controller is unreachable", async () => {
    const fake = signedIn().on("session_restore", session({ principal: null, unreachable: true }));
    renderApp(fake);
    expect(await screen.findByText("Could not reach http://10.0.0.5:8000.")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(fake.called("session_restore").length).toBeGreaterThanOrEqual(2);
  });

  it("switches between saved controllers from the sign-in screen", async () => {
    const profiles = [
      { id: "a", name: "Lab", baseUrl: "http://10.0.0.5:8000", kind: "remote", signedIn: false },
      { id: "b", name: "Office", baseUrl: "http://10.1.0.9:8000", kind: "remote", signedIn: false },
    ];
    const fake = signedIn().on("session_restore", session({ principal: null, profiles }));
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Switch controller" }));
    await user.click(screen.getByRole("menuitem", { name: "Office — http://10.1.0.9:8000" }));
    await waitFor(() => expect(fake.called("session_switch")[0]!.args).toEqual({ id: "b" }));
  });

  it("after a relaunch, the saved local session comes back once the controller is up", async () => {
    const local = [{ id: "l", name: "This computer", baseUrl: "http://127.0.0.1:18000", kind: "local", signedIn: true }];
    const fake = signedIn()
      .on("session_restore", session({ principal: null, profiles: local, unreachable: true }))
      .on("standalone_status", { ...STANDALONE_OFF, phase: "starting", enabled: true, stage: "Starting PostgreSQL" });
    renderApp(fake);
    expect(await screen.findByText("Starting PostgreSQL")).toBeInTheDocument();
    fake.on("session_restore", session({ profiles: local }));
    act(() => fake.emit("lycosa://standalone", { ...STANDALONE_OFF, phase: "running", enabled: true, apiUrl: "http://127.0.0.1:18000" }));
    expect(await screen.findByRole("heading", { name: "Nodes", level: 1 })).toBeInTheDocument();
    expect(fake.called("standalone_sign_in")).toHaveLength(0);
  });

  it("after Sign out it doesn't sign in by itself, also at the next start", async () => {
    const make = () => signedIn()
      .on("session_restore", session({ profiles: [HERE] })).on("session_logout", null)
      .on("standalone_status", { ...STANDALONE_OFF, phase: "running", enabled: true, apiUrl: HERE.baseUrl })
      .on("standalone_sign_in", ADMIN);
    const fake = make();
    const first = renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Account and controllers" }));
    fake.on("session_restore", session({ principal: null, profiles: [HERE] }));
    await user.click(screen.getByRole("menuitem", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    first.unmount();
    const again = make().on("session_restore", session({ principal: null, profiles: [HERE] }));
    renderApp(again);
    await user.click(await screen.findByRole("button", { name: "Sign in to this computer" }));
    expect(await screen.findByRole("heading", { name: "Nodes", level: 1 })).toBeInTheDocument();
    expect(again.called("standalone_sign_in")).toHaveLength(1);
  });
});

describe("shell", () => {
  it("shows identity, signs out and goes back to sign-in", async () => {
    const fake = signedIn().on("session_logout", null);
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Account and controllers" }));
    expect(screen.getByText("admin@lycosa.local")).toBeInTheDocument();
    fake.on("session_restore", session({ principal: null }));
    await user.click(screen.getByRole("menuitem", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(fake.called("session_logout")).toHaveLength(1);
  });

  it("follows the live event stream and raises alerts", async () => {
    const fake = signedIn();
    renderApp(fake);
    await screen.findByRole("heading", { name: "Nodes", level: 1 });
    await waitFor(() => expect(fake.called("events_start")).toHaveLength(1));
    await userEvent.setup().click(screen.getByRole("button", { name: /Show the cards at the right/ }));
    act(() => fake.emit("lycosa://events", { type: "status", connected: true }));
    expect(await screen.findByText("live")).toBeInTheDocument();
    const before = fake.apiCall("GET", "/api/v1/nodes").length;
    act(() => fake.emit("lycosa://events", { type: "event", event: { type: "node.connected", ts: "", data: { name: "gpu-box" } } }));
    expect(await screen.findByText("Node gpu-box connected")).toBeInTheDocument();
    await waitFor(() => expect(fake.apiCall("GET", "/api/v1/nodes").length).toBeGreaterThan(before));
    act(() => fake.emit("lycosa://events", { type: "event", event: { type: "alert.created", ts: "", data: { message: "Node gpu-box offline" } } }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Node gpu-box offline");
  });

  it("a heartbeat asks for the readings only, a registration for everything", async () => {
    const node = { id: "n1", name: "gpu-box", status: "online", has_model: false };
    const fake = signedIn().route("GET /api/v1/nodes", [node]).route("GET /api/v1/nodes/:id/recommendations", recommendations());
    renderApp(fake);
    await screen.findByText(/gpu-box has no local model/);
    const lists = () => fake.apiCall("GET", "/api/v1/nodes").length;
    const advice = () => fake.apiCall("GET", "/api/v1/nodes/n1/recommendations").length;
    await waitFor(() => expect(advice()).toBe(1));
    await userEvent.setup().click(screen.getByRole("button", { name: /Show the cards at the right/ }));
    const say = (type: string) => act(() => fake.emit("lycosa://events", { type: "event", event: { type, ts: "", data: { node_id: "n1", name: "gpu-box" } } }));
    const before = lists();
    say("node.metrics.updated");
    await waitFor(() => expect(lists()).toBeGreaterThan(before));
    expect(advice()).toBe(1);
    say("node.registered");
    await waitFor(() => expect(advice()).toBe(2));
    expect(screen.getByText("Node gpu-box sent its hardware and models")).toBeInTheDocument();
  });

  it("a 401 from any screen re-validates the session", async () => {
    const fake = signedIn().route("GET /api/v1/nodes", () => {
      throw apiError(401, "Session expired");
    });
    renderApp(fake);
    fake.on("session_restore", session({ principal: null }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("toggles and remembers the theme", async () => {
    const fake = signedIn();
    renderApp(fake);
    await waitFor(() => expect(fake.called("set_window_theme").at(-1)?.args).toEqual({ mode: "light" }));
    const user = userEvent.setup();
    const choose = async (name: string) => {
      await user.click(await screen.findByRole("button", { name: "Account and controllers" }));
      await user.click(screen.getByRole("menuitem", { name }));
    };
    await choose("Dark mode");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("lycosa_theme_mode")).toBe("dark");
    await waitFor(() => expect(fake.called("set_window_theme").at(-1)?.args).toEqual({ mode: "dark" }));
    await choose("Light mode");
    await waitFor(() => expect(fake.called("set_window_theme").at(-1)?.args).toEqual({ mode: "light" }));
    expect(localStorage.getItem("lycosa_theme_mode")).toBe("light");
  });

  it("restores the native title bar's saved theme before sign-in", async () => {
    localStorage.setItem("lycosa_theme_mode", "dark");
    const fake = firstRun();
    renderApp(fake);
    await screen.findByRole("button", { name: "Use another computer" });
    await waitFor(() => expect(fake.called("set_window_theme").at(-1)?.args).toEqual({ mode: "dark" }));
  });

  it("adds a controller from the account menu", async () => {
    const fake = signedIn().on("session_add_profile", ADMIN);
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Account and controllers" }));
    await user.click(screen.getByRole("menuitem", { name: /Add controller/ }));
    expect(screen.getByRole("dialog", { name: "Add a controller" })).toBeInTheDocument();
    expect(screen.getByLabelText("Controller URL")).toHaveValue("");
  });
});

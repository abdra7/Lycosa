import { describe, expect, it } from "vitest";

import { agentCommands } from "./AddNodeDialog";
import { controllerUrlForOtherDevices, isLoopbackHost } from "./useControllerAddress";
import { hitTest, NODE_RADIUS, placed, zoomed } from "./graphPlaces";

describe("add-node helpers", () => {
  it("recognizes loopback controller URLs", () => {
    expect(isLoopbackHost("http://localhost:8000")).toBe(true);
    expect(isLoopbackHost("http://127.0.0.1:18000")).toBe(true);
    expect(isLoopbackHost("http://192.168.1.10:8000")).toBe(false);
    expect(isLoopbackHost("not a url")).toBe(false);
  });

  it("swaps a loopback host for the LAN IP and leaves others alone", () => {
    expect(controllerUrlForOtherDevices("http://localhost:8000", "192.168.1.20")).toBe("http://192.168.1.20:8000");
    expect(controllerUrlForOtherDevices("http://localhost:8000", null)).toBe("http://localhost:8000");
    expect(controllerUrlForOtherDevices("http://10.0.0.5:8000", "192.168.1.20")).toBe("http://10.0.0.5:8000");
  });

  it("builds per-OS agent commands", () => {
    const win = agentCommands("http://10.0.0.5:8000", "lyc_x_y", true);
    expect(win.install).toContain("install-agent.ps1");
    expect(win.run).toBe("lycosa-agent run --controller-url http://10.0.0.5:8000 --api-key lyc_x_y");
    const nix = agentCommands("http://10.0.0.5:8000", "lyc_x_y", false);
    expect(nix.install).toContain("install-agent.sh");
    expect(nix.run).toBe(win.run);
    // the new computer gets the agent that fits the controller
    expect(agentCommands("http://10.0.0.5:8000", "k", true, "0.8.1").install).toBe("irm https://raw.githubusercontent.com/abdra7/Lycosa/v0.8.1/scripts/install-agent.ps1 | iex");
    for (const unknown of [null, "dev"]) expect(agentCommands("http://10.0.0.5:8000", "k", false, unknown).install).toContain("/Lycosa/main/scripts/install-agent.sh");
  });
});

describe("the places in the graph", () => {
  const ids = (n: number) => Array.from({ length: n }, (_, i) => `n${i}`);

  it("puts no computer on another one or on the controller, whatever the number", () => {
    for (const n of [1, 2, 3, 5, 9]) {
      const all = [{ x: 0, y: 0 }, ...placed(ids(n), 804, 322).spots.values()];
      expect(all).toHaveLength(n + 1);
      // the name and two lines are below a circle
      all.forEach((a, i) => all.slice(i + 1).forEach((b) => expect(Math.abs(a.x - b.x) > 120 || Math.abs(a.y - b.y) >= 128).toBe(true)));
    }
  });

  it("shows all of them in a low window too", () => {
    for (const n of [1, 4, 7]) {
      const { spots, view } = placed(ids(n), 804, 322);
      for (const p of spots.values()) {
        expect(view.y + (p.y - NODE_RADIUS) * view.zoom).toBeGreaterThanOrEqual(0);
        expect(view.y + (p.y + NODE_RADIUS + 52) * view.zoom).toBeLessThanOrEqual(322);
      }
    }
  });

  it("finds the computer under the mouse, and zooms around it", () => {
    const { spots } = placed(["a"], 800, 600);
    const a = spots.get("a")!;
    expect(hitTest(spots, a.x + NODE_RADIUS, a.y)).toBe("a");
    expect(hitTest(spots, 0, 0)).toBeNull(); // the controller has no page
    expect(zoomed({ zoom: 1, x: 10, y: 20 }, 2, { x: 10, y: 20 })).toEqual({ zoom: 2, x: 10, y: 20 });
    expect([zoomed({ zoom: 1, x: 0, y: 0 }, 99, a).zoom, zoomed({ zoom: 1, x: 0, y: 0 }, 0.01, a).zoom]).toEqual([3, 0.4]);
  });
});

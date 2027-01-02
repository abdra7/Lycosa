// The ring in a chat: how full its model's memory is, or how much of the plan is used.
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { DEFAULT_CLI_SETTINGS } from "../api/cli";
import { UsageRing } from "../features/commands/Usage";
import { signedIn } from "./fakeTransport";
import { renderWith } from "./render";

const settings = (more: object) => ({ ...DEFAULT_CLI_SETTINGS, ...more });
const context = (more: object = {}) => ({ used: 170_000, estimated: false, model: "m1", provider: "openai", node: null, ...more });
const account = (more: object) => ({ id: "x1", provider: "openai", provider_name: "OpenAI", label: "", usable: true, status: "active", auth_method: "api_key", is_local: false, ...more });
const show = (chat: object, accounts: object[], models: object[] = []) => {
  const fake = signedIn().route("GET /api/v1/llm/accounts", accounts).route("GET /api/v1/llm/accounts/:id/models", { models })
    .route("GET /api/v1/nodes/:id/models", { default_model: null, default_installed: true, used_when_blank: null, runtimes: [{ name: "ollama", models: [{ name: "small:8b", context_length: 8000 }] }] })
    .route("GET /api/v1/llm/claude-subscription/nodes", [{ node_id: "n1", node_name: "pc", plan_usage: { five_hour: { utilization: 0.42, resets_at: 1_800_000_000 }, seven_day: { utilization: 0.95, resets_at: null } } }]);
  renderWith(fake, <UsageRing chat={{ tokens: null, ...chat } as never} />);
};

describe("the ring of a chat", () => {
  it("says how full the memory of an account's model is, and more with a click", async () => {
    show({ context: context(), settings: settings({ llm_account_id: "x1", model: "m1" }), tokens: { total: 900_000, estimated: false } }, [account({})], [{ id: "m1", context_window: 200_000 }]);
    const ring = await screen.findByRole("button", { name: "Context: 85% used" });
    expect(ring).toHaveClass("near");
    await userEvent.click(ring);
    const more = screen.getByRole("dialog", { name: "What this chat uses" });
    expect(more).toHaveTextContent("170,000 of 200,000 tokens");
    expect(more).toHaveTextContent("900,000 tokens in all its answers");
  });

  it("knows the model of a computer", async () => {
    show({ context: context({ used: 2000, estimated: true, model: "small:8b", provider: "", node: "n1" }), settings: settings({}) }, []);
    expect(await screen.findByRole("button", { name: "Context: 25% used" })).toBeInTheDocument();
  });

  it("shows the plan of a subscription, also before the first answer", async () => {
    show({ context: null, settings: settings({ llm_account_id: "x1" }) }, [account({ provider: "claude_subscription", provider_name: "Claude", auth_method: "node_sign_in", node_id: "n1" })]);
    await userEvent.click(await screen.findByRole("button", { name: "5-hour: 42% used" }));
    const more = within(screen.getByRole("dialog"));
    expect(more.getByRole("progressbar", { name: "7-day limit used" })).toHaveAttribute("aria-valuenow", "95");
  });

  it("claims no percentage where nobody says how much the model holds, and is not there without a use", async () => {
    show({ context: context({ used: 12_500 }), settings: settings({ llm_account_id: "x1" }) }, [account({})], [{ id: "m1", context_window: null }]);
    expect(await screen.findByRole("button", { name: "Context: 12k used" })).toBeInTheDocument();
  });
});

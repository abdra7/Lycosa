// The Usage page (ADR-079): what the controller added up, and an unknown cost
// that says so.

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { ApiCall } from "../ipc/transport";
import type { UsageDays, UsageSummary, UsageSums } from "../api/types";
import { costOf, money, share, short } from "../features/usage/format";
import { ticks } from "../features/usage/UsageChart";
import { apiError, signedIn } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const sums = (more: Partial<UsageSums> = {}): UsageSums => ({ requests: 1, tokens: 1000, estimated_tokens: 0, priced_tokens: 0, cost: null, kind: "unknown", ...more });
const iso = (n: number) => new Date(Date.UTC(2026, 11, 29) - n * 86_400_000).toISOString().slice(0, 10);

const GEMINI = { provider: "gemini", name: "Google Gemini", ...sums({ requests: 5, tokens: 6000, priced_tokens: 6000, cost: 1.5, kind: "list" }) };
const PLAN = { provider: "claude_subscription", name: "Claude subscription", ...sums({ requests: 2, tokens: 3000, priced_tokens: 1500, cost: 4, kind: "plan" }) };
const OLLAMA = { provider: "ollama", name: "Ollama", ...sums({ requests: 3, tokens: 800, estimated_tokens: 800, kind: "local" }) };
const GROQ = { provider: "groq", name: "Groq", ...sums({ requests: 2, tokens: 150 }) };
const ROUTER = { provider: "openrouter", name: "OpenRouter", ...sums({ requests: 1, tokens: 50, priced_tokens: 50, cost: 0.25, kind: "reported" }) };
const ALL = [GEMINI, PLAN, OLLAMA, GROQ, ROUTER];

function page(days: UsageDays = 30, more: Partial<UsageSummary> = {}, providers = ALL): UsageSummary {
  const total = (f: (p: UsageSums) => number) => providers.reduce((n, p) => n + f(p), 0);
  const by_day = Array.from({ length: days }, (_, i) => ({ day: iso(days - 1 - i), providers: [] as UsageSummary["by_day"][number]["providers"], ...sums({ requests: 0, tokens: 0 }) }));
  by_day[days - 1] = { day: iso(0), providers: providers.map(({ provider, tokens, cost }) => ({ provider, tokens, cost })), ...sums({ requests: total((p) => p.requests), tokens: total((p) => p.tokens), priced_tokens: 7550, cost: 5.75, kind: "list" }) };
  return {
    days,
    time_zone: "Asia/Riyadh",
    first_day: iso(days - 1),
    last_day: iso(0),
    totals: { ...sums({ requests: 13, tokens: total((p) => p.tokens), estimated_tokens: 800, priced_tokens: 7550, cost: 5.75, kind: "list" }), failed: 2, stopped: 1, uncounted: 0, input: 9000, output: 1000, input_since: 8000, cached: 6000, reasoning: 300, billed: 0.25, billed_by: ["OpenRouter"] },
    providers,
    models: providers.map((p) => ({ ...p, model: p.provider === "claude_subscription" ? "default" : `${p.provider}-model` })),
    by_day,
    sources: { list: 6000, plan: 3000, local: 800, unknown: 150, reported: 50 },
    other_currencies: {},
    details_since: iso(60),
    prices_checked: "2026-12-29",
    ...more,
  };
}

const daysOf = (call: ApiCall) => Number(call.query?.find(([k]) => k === "days")?.[1]) as UsageDays;
const usage = (answer: UsageSummary | ((call: ApiCall) => unknown) = page()) => signedIn().route("GET /api/v1/llm/usage/summary", typeof answer === "function" ? answer : () => answer);

async function open(fake = usage()) {
  renderApp(fake);
  await openPage("Usage");
  await screen.findByRole("heading", { name: "Breakdown" });
  return fake;
}
const row = (name: RegExp) => within(screen.getByRole("table")).getByRole("row", { name });

describe("the Usage page", () => {
  it("asks for 30 days in the user's time zone and shows the sums", async () => {
    const fake = await open();
    const [call] = fake.apiCall("GET", "/api/v1/llm/usage/summary");
    expect(daysOf(call!)).toBe(30);
    expect(call!.query!.find(([k]) => k === "time_zone")![1]).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone);
    expect(screen.getByText("Nov 30 to Dec 29")).toBeInTheDocument();
    expect(screen.getByTitle("10,000 tokens")).toHaveTextContent("10.0K");
    expect(screen.getByText("$5.75", { selector: ".usage-cost" })).toHaveTextContent("at public API prices *");
    expect(screen.getByText(/of these tokens cost with a normal API key/)).toHaveTextContent("75.5%");
    const tile = (name: string) => screen.getByText(name, { selector: "dt" }).parentElement!;
    expect(tile("Requests")).toHaveTextContent("132 failed, 1 stopped");
    expect(tile("Cached input")).toHaveTextContent("6.00K75.0% of the input");
    expect(tile("New input")).toHaveTextContent("2.00Knot from the cache");
    expect(tile("Output")).toHaveTextContent("1.00K300 of it is reasoning");
    expect(tile("Really billed")).toHaveTextContent("$0.25reported by OpenRouter");
  });

  it("never shows an unknown cost as nothing, and says where each cost comes from", async () => {
    await open();
    expect(row(/gemini-model/)).toHaveTextContent("$1.50public price");
    expect(row(/Plan default/)).toHaveTextContent("$4.00for 50.0% of the tokens");
    expect(row(/ollama-model/)).toHaveTextContent("estimated8.0%no billyour computer");
    expect(row(/groq-model/)).toHaveTextContent("unknownno price known");
    expect(row(/openrouter-model/)).toHaveTextContent("$0.25billed");
    expect(document.body).not.toHaveTextContent("$0.00");
    expect(document.body).not.toHaveTextContent("≈");
    const source = (name: string) => screen.getByText(name, { selector: "dt" }).nextElementSibling;
    expect(source("From public prices")).toHaveTextContent("60.0%");
    expect(source("Unknown")).toHaveTextContent("1.5%");
    expect(screen.queryByText("From your own prices")).toBeNull();
  });

  it("shows the providers' logos, and a letter for one without", async () => {
    await open(usage(page(30, {}, [...ALL, { ...GROQ, provider: "openai_compatible", name: "OpenAI-compatible endpoint" }])));
    const icon = (name: RegExp) => row(name).querySelector(".provider-icon")!;
    expect(icon(/gemini-model/).querySelector("img")).toHaveAttribute("src", "/provider-logos/gemini.png");
    expect(icon(/openai_compatible-model/)).toHaveTextContent("O");
    expect(icon(/gemini-model/)).toHaveAttribute("aria-hidden", "true");
  });

  it("keeps the numbers of the last period, marked as old, until the new ones are there", async () => {
    let answer: (v: UsageSummary) => void = () => {};
    const fake = usage((call) => (daysOf(call) === 30 ? page() : new Promise<UsageSummary>((r) => (answer = r))));
    await open(fake);
    await userEvent.setup().click(screen.getByRole("button", { name: "7 days" }));
    expect(screen.getByText("Nov 30 to Dec 29")).toBeInTheDocument();
    expect(document.querySelector(".usage-old")).toHaveAttribute("aria-busy", "true");
    answer(page(7));
    expect(await screen.findByText("Dec 23 to Dec 29")).toBeInTheDocument();
    expect(document.querySelector(".usage-old")).toBeNull();
  });

  it("reads each day with the keyboard, and the table by day has the same numbers", async () => {
    await open();
    const user = userEvent.setup();
    const chart = screen.getByRole("group", { name: /Tokens of each day, most on Tue, Dec 29, 2026: 10.0K/ });
    chart.focus();
    await user.keyboard("{ArrowLeft}");
    const tip = screen.getByRole("status");
    expect(tip).toHaveTextContent("Tue, Dec 29, 2026");
    expect(tip).toHaveTextContent("10,000 tokens");
    expect(tip).toHaveTextContent("Google Gemini6.00K");
    expect(tip).toHaveTextContent("Other200"); // Groq and OpenRouter
    await user.keyboard("{Home}");
    expect(screen.getByRole("status")).toHaveTextContent("Mon, Nov 30, 2026Nothing used");
    await user.keyboard("{End}");
    await user.click(within(screen.getByText("Each day").closest("section")!).getByRole("button", { name: "Cost" }));
    fireEvent.keyDown(chart, { key: "End" });
    expect(screen.getByRole("status")).toHaveTextContent("$5.75");
    expect(screen.getByRole("status")).toHaveTextContent("Ollama—");
    await user.click(screen.getByRole("button", { name: "Day" }));
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(31);
    expect(row(/Tue, Dec 29, 2026/)).toHaveTextContent("1310,000");
    expect(row(/Mon, Nov 30, 2026/)).toHaveTextContent("———");
  });

  it("keeps a provider's color when another period is chosen", async () => {
    const other = page(7, {}, [{ ...GROQ, tokens: 9000 }, GEMINI, OLLAMA]);
    await open(usage((call) => (daysOf(call) === 7 ? other : page())));
    const color = (name: string) => screen.getByText(name, { selector: ".usage-legend > span" }).querySelector(".usage-key")!.className;
    const before = color("Google Gemini");
    expect(color("Ollama")).toBe("usage-key s3");
    await userEvent.setup().click(screen.getByRole("button", { name: "7 days" }));
    await screen.findByText("Dec 23 to Dec 29");
    expect(color("Google Gemini")).toBe(before);
    expect(color("Ollama")).toBe("usage-key s3");
    expect(color("Groq")).toBe("usage-key s2"); // the place that became free
  });

  it("says from which day the cache is counted when that is inside the period", async () => {
    await open(usage(page(30, { details_since: iso(3) })));
    expect(screen.getByText(/75\.0% of the input, since Dec 26/)).toBeInTheDocument();
    expect(screen.getByText(/at least 300 of it is reasoning/)).toBeInTheDocument();
  });

  it("says that nothing is known when nothing is", async () => {
    const quiet = page(30, { details_since: null, sources: { unknown: 150 }, prices_checked: null }, [GROQ]);
    quiet.totals = { ...quiet.totals, tokens: 150, cost: null, priced_tokens: 0, billed: null, billed_by: [] };
    quiet.by_day[29] = { ...quiet.by_day[29]!, cost: null, tokens: 150, kind: "unknown" };
    await open(usage(quiet));
    expect(screen.getByText("Cost unknown", { selector: ".usage-cost" })).toBeInTheDocument();
    expect(screen.getByText("no provider reported a bill")).toBeInTheDocument();
    expect(screen.getByText("not reported")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Cost" }));
    expect(screen.getByText("No cost is known")).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent("$0.00");
  });

  it("helps when nothing was used yet", async () => {
    const empty = page(30, { sources: {}, details_since: null }, []);
    empty.totals = { ...empty.totals, requests: 0, tokens: 0 };
    renderApp(usage(empty));
    await openPage("Usage");
    expect(await screen.findByText("Nothing used in these 30 days")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "90 days" })).toBeEnabled();
  });

  it("shows an error with Retry, and names a controller that is too old", async () => {
    let broken = true;
    renderApp(
      usage(() => {
        if (broken) throw apiError(500, "The database is away");
        return page();
      }),
    );
    await openPage("Usage");
    expect(await screen.findByRole("alert")).toHaveTextContent("Your usage can't be shown");
    broken = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: "Breakdown" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("tells an older controller from an error", async () => {
    renderApp(signedIn());
    await openPage("Usage");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Update Lycosa there"));
  });
});

describe("numbers in words", () => {
  it("shortens large ones without a jump", () => {
    expect([0, 999, 1000, 12_345, 123_456, 999_949, 999_950, 48_213_900, 2_500_000_000].map(short)).toEqual(["0", "999", "1.00K", "12.3K", "123K", "1.00M", "1.00M", "48.2M", "2.50B"]);
  });
  it("never turns a small part or a small cost into nothing", () => {
    expect([share(1, 100_000), share(0, 5), share(5, 5), share(99_999, 100_000), share(1, 3), share(1, 0)]).toEqual(["< 0.1%", "0%", "100%", "> 99.9%", "33.3%", "0%"]);
    expect([money(0.0004), money(0), money(1234.5)]).toEqual(["< $0.01", "$0.00", "$1,234.50"]);
    expect(costOf(sums({ kind: "reported", cost: 0, priced_tokens: 1000 }))).toEqual({ text: "$0.00", note: "billed", known: true });
    expect(costOf(sums({ kind: "plan" })).text).toBe("in your plan");
  });
  it("finds round steps for the chart", () => {
    expect(ticks(0)).toEqual([0]);
    expect(ticks(7)).toEqual([0, 2, 4, 6, 8]);
    expect(ticks(6_800_000)).toEqual([0, 2e6, 4e6, 6e6, 8e6]);
    expect(ticks(100)).toEqual([0, 25, 50, 75, 100]);
    expect(ticks(0.03).at(-1)).toBeCloseTo(0.03);
  });
});

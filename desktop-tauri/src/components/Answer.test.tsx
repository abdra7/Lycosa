import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ToastProvider } from "../state/toast";
import { Answer } from "./Answer";
import { forReading } from "./answerText";

const show = (text: string, streaming = false) => render(<ToastProvider><Answer text={text} streaming={streaming} /></ToastProvider>).container.querySelector<HTMLElement>(".answer")!;
/** What a person sees: the formula's own source is in the page, but not shown. */
const seen = (el: HTMLElement) => {
  const copy = el.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("annotation, button").forEach((x) => x.remove());
  return copy.textContent ?? "";
};

describe("a model's answer", () => {
  it("shows bold text, headings and lists without their marks", () => {
    const el = show("## Plan\n\n**Solution:** do *this*:\n\n- one\n- `two`\n\n1. first\n2. second");
    expect(seen(el)).not.toMatch(/[*#`]|^- /m);
    expect(within(el).getByRole("heading", { name: "Plan" })).toBeInTheDocument();
    expect(within(el).getByText("Solution:").tagName).toBe("STRONG");
    expect(within(el).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["one", "two", "first", "second"]);
  });

  it("shows formulas instead of their LaTeX", () => {
    // the answer of a local DeepSeek model that showed the problem
    const el = show("**Solution:**\n\nWe need to calculate \\(17 + 25\\).\n\n\\[\n17 + 25 = \\boxed{42}\n\\]");
    expect(seen(el).replace(/\s+/g, " ")).toBe("Solution:We need to calculate 17+25.17+25=42");
    expect(el.querySelectorAll("math")).toHaveLength(2);
    expect(el.querySelector('math[display="block"]')).not.toBeNull();
    expect(show("so $x^2$ and \\(y\\)").querySelectorAll("math")).toHaveLength(2);
    expect(show("1. first \\[a = b\\]\n2. second").querySelectorAll("li")).toHaveLength(2);
  });

  it("leaves money and variables alone", () => {
    for (const text of ["It costs $5 and $10.", "$20/month or $30/month", "$5-$10", "echo $HOME/$USER"]) {
      const el = show(text);
      expect(el.querySelector("math")).toBeNull();
      expect(el.textContent).toBe(text);
    }
  });

  it("keeps the marks in code and in text to copy, and copies it as written", async () => {
    const user = userEvent.setup();
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
    const code = "# **title**\nprice = \"\\(5\\) $x^2$\"\n\n  - item";
    const el = show(`Copy this:\n\n\`\`\`text\n${code}\n\`\`\`\n\nand \`**this**\``);
    expect(el.querySelector("pre")!.textContent).toBe(code);
    expect(within(el).getByText("**this**").tagName).toBe("CODE");
    await user.click(screen.getByRole("button", { name: "Copy" }));
    expect(write).toHaveBeenCalledWith(code);
  });

  it("keeps the line breaks of plain text, without empty lines of its own", () => {
    const el = show("one\ntwo  \nthree\n\n- a\n  - b\n- c");
    expect(el.querySelector("p")!.textContent).toBe("one\ntwo\nthree");
    expect(el.querySelector("br")).toBeNull();
    expect(el.querySelector("ul")!.innerHTML).toBe('<li>a<ul dir="auto"><li>b</li></ul></li><li>c</li>');
  });

  it("never runs HTML, loads a picture or hides an address", () => {
    const el = show("<img src=x onerror=alert(1)><b>hi</b>\n\n![chart](https://evil.example/p.png?q=1)\n\n[your bank](https://evil.example/login) https://lycosa.example/a");
    expect(el.querySelector("img, b, a, script")).toBeNull();
    expect(el.textContent).toContain("<b>hi</b>");
    expect(el.textContent).toContain("[chart: https://evil.example/p.png?q=1]");
    expect(el.textContent).toContain("your bank (https://evil.example/login)");
    expect(el.textContent!.match(/lycosa\.example/g)).toHaveLength(1);
  });

  it("starts Arabic lists and tables at the right", () => {
    const el = show("- أولاً\n- ثانياً\n\n| أ | ب |\n|---|---|\n| ١ | ٢ |");
    expect(el.querySelector("ul")).toHaveAttribute("dir", "auto");
    expect(el.querySelector("table")!.parentElement).toHaveAttribute("dir", "auto");
    expect(within(el).getAllByRole("cell")).toHaveLength(2);
  });

  it("shows no half-written marks while the answer arrives", () => {
    const whole = "## Plan\n\nThis is **very important** text with `code` in it.\n\n**Note:** done";
    for (let n = 1; n <= whole.length; n++) {
      const text = seen(show(whole.slice(0, n), true));
      expect(text, whole.slice(0, n)).not.toMatch(/\*\*|#/);
      expect(text).toContain("▍");
    }
    // inside code everything stays as it comes
    expect(show("```py\nx = 2 **", true).querySelector("pre")!.textContent).toBe("x = 2 **▍");
  });
});

describe("forReading", () => {
  it("changes nothing inside code, also when the fence is still open", () => {
    for (const text of ["```\n\\(a\\) $x^2$\n```", "`\\(a\\)`", "~~~js\n\\[a\\]", "```\na\n````x\n```"]) expect(forReading(text)).toBe(text);
    expect(forReading("`\\(a\\)` \\(b\\) `$c^2$`")).toBe("`\\(a\\)` $$b$$ `$c^2$`");
  });
});

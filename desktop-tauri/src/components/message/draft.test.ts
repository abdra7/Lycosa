import { describe, expect, it } from "vitest";

import { asBody, type Message } from "../../api/attachments";
import { asFile, beside, LONG_PASTE, named, places, readBack, ready, repaired, shown, sizeOf, tooLong, unless } from "./draft";

const file = (n: number, size = 5_000) => ({ name: `pasted-text-${n}.txt`, text: "x".repeat(size) });
const TWO: Message = { text: "قارن [pasted-text-1.txt] مع [pasted-text-2.txt] now", pasted: [file(1), file(2, 9_000)] };

describe("a pasted text in the box", () => {
  it("is a file only when it is long, with the next number", () => {
    expect(asFile("x".repeat(LONG_PASTE), [], 0)).toBeNull();
    expect(asFile("x".repeat(LONG_PASTE + 1), [], 0)?.name).toBe("pasted-text-1.txt");
    expect(asFile("x".repeat(LONG_PASTE + 1), [file(1), file(7)], 2)?.name).toBe("pasted-text-8.txt");
    expect(asFile("x".repeat(LONG_PASTE + 1), [], 20)).toBeNull(); // the controller takes 20
  });

  it("stands at its place with its size, and comes back as its name in brackets", () => {
    const box = shown(TWO);
    expect(box).not.toContain("[");
    expect(box).toMatch(/5\u00a0KB/);
    expect(readBack(box, TWO.pasted)).toEqual(TWO);
    expect(places(box, TWO.pasted).map((p) => p.pasted.name)).toEqual(["pasted-text-1.txt", "pasted-text-2.txt"]);
    // the same name in a text that nobody pasted is only text
    expect(shown({ text: "see [pasted-text-9.txt]", pasted: [] })).toBe("see [pasted-text-9.txt]");
  });

  it("goes as a whole, whatever part of it was deleted", () => {
    const box = shown(TWO);
    const [first] = places(box, TWO.pasted);
    for (const [from, to] of [[first!.to - 1, first!.to], [first!.from, first!.from + 1], [first!.from + 4, first!.to + 2], [first!.from - 2, first!.from + 6]] as const) {
      const { text, cursor } = repaired(box, box.slice(0, from) + box.slice(to), TWO.pasted)!;
      expect(readBack(text, TWO.pasted).text, `${from}-${to}`).not.toMatch(/pasted-text-1|\u2066\u00a0{3}\S*\u2069?$/);
      expect(places(text, TWO.pasted)).toHaveLength(1);
      expect(cursor).toBe(Math.min(from, first!.from));
    }
  });

  it("isn't touched by a change beside it, and what is written inside it comes after it", () => {
    const box = shown(TWO);
    const [first] = places(box, TWO.pasted);
    expect(repaired(box, `${box}!`, TWO.pasted)).toBeNull();
    expect(repaired(box, box.slice(0, first!.from) + box.slice(first!.to), TWO.pasted)).toBeNull();
    const inside = first!.from + 9;
    expect(repaired(box, `${box.slice(0, inside)}Z${box.slice(inside)}`, TWO.pasted)).toEqual({ text: `${box.slice(0, first!.to)}Z${box.slice(first!.to)}`, cursor: first!.to + 1 });
  });

  it("lets the cursor jump over it", () => {
    const files = places(shown(TWO), TWO.pasted);
    const { from, to } = files[0]!;
    expect([beside(from + 1, from, files), beside(to - 1, to, files), beside(from, from - 1, files), beside(from + 2, 999, files)]).toEqual([to, from, from, from]);
  });
});

describe("what is sent", () => {
  it("has only the files that the text still names", () => {
    const left = { text: " look at [pasted-text-2.txt] ", pasted: TWO.pasted };
    expect(named(left)).toEqual([TWO.pasted[1]]);
    expect(asBody("prompt", ready(left)!)).toEqual({ prompt: "look at [pasted-text-2.txt]", attachments: [TWO.pasted[1]] });
    expect(asBody("text", ready({ text: "hello", pasted: TWO.pasted })!)).toEqual({ text: "hello" });
  });

  it("is never cut: too much is said in words, and not sent", () => {
    const much = { text: "read [pasted-text-1.txt]", pasted: [file(1, 200_000)] };
    expect(tooLong(much)).toBe("Too long: 200,024 of 200,000 characters. Take a pasted text out.");
    expect(tooLong({ text: "y".repeat(200_001), pasted: [] })).toMatch(/Make it shorter/);
    expect(tooLong({ text: "y".repeat(200_000), pasted: [] })).toBeNull();
    expect([ready(much), ready({ text: "  ", pasted: [] })]).toEqual([null, null]);
  });

  it("comes back when it was refused, unless something new was written", () => {
    expect(unless({ text: " ", pasted: [] }, TWO)).toBe(TWO);
    expect(unless({ text: "new", pasted: [] }, TWO).text).toBe("new");
  });

  it("shows a size that isn't 0", () => expect([sizeOf(12), sizeOf(75_432), sizeOf(2_000_000)]).toEqual(["1 KB", "74 KB", "1,953 KB"]));
});

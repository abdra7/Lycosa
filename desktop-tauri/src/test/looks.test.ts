// What a picture showed to be wrong, and no other test can see.
import { readFileSync } from "node:fs";
import { inflateSync } from "node:zlib";
import { describe, expect, it } from "vitest";

/** The colors of the first line of a picture with a palette. */
function firstLine(file: string): number[][] {
  const png = readFileSync(file);
  const wide = png.readUInt32BE(16);
  const bits = png[24]!;
  const parts: Record<string, Buffer[]> = {};
  for (let at = 8; at < png.length; at += 12 + png.readUInt32BE(at)) (parts[png.toString("latin1", at + 4, at + 8)] ??= []).push(png.subarray(at + 8, at + 8 + png.readUInt32BE(at)));
  const raw = inflateSync(Buffer.concat(parts["IDAT"]!));
  const line = [...raw.subarray(1, 1 + Math.ceil((wide * bits) / 8))];
  if (raw[0] === 1 || raw[0] === 4) line.forEach((v, i) => { line[i] = (v + (line[i - 1] ?? 0)) & 255; });
  if (raw[0] === 3) line.forEach((v, i) => { line[i] = (v + ((line[i - 1] ?? 0) >> 1)) & 255; });
  const colors = parts["PLTE"]![0]!;
  return Array.from({ length: wide }, (_, x) => { const n = (line[(x * bits) >> 3]! >> (8 - bits - ((x * bits) % 8))) & ((1 << bits) - 1); return [...colors.subarray(n * 3, n * 3 + 3)]; });
}
const styles = (name: string) => readFileSync(`src/styles/${name}.css`, "utf8");

describe("how it looks", () => {
  it("has no white edge around the dark logo of Z.ai", () => {
    expect(firstLine("public/provider-logos/zai.png").filter((c) => Math.max(...c) > 90)).toEqual([]);
  });

  it("keeps a long command and a long button inside the card of a question", () => {
    expect(styles("app")).toMatch(/\.corner-card \{[^}]*grid-template-columns: minmax\(0, 1fr\)/);
    expect(styles("app")).toMatch(/\.corner-actions \.btn \{[^}]*white-space: normal/);
  });

  it("shows the computers on an open canvas, as a workflow", () => {
    for (const [file, name] of [["nodes", "graph-canvas"], ["workflows", "wf-canvas"]] as const) expect(styles(file)).toMatch(new RegExp(`\\.${name} \\{ position: fixed; inset: 0;`));
    expect(styles("nodes")).not.toMatch(/\.graph-canvas \{[^}]*border:/);
    // only the canvas is open: the numbers stay in their cards
    expect(styles("nodes")).toMatch(/\.numbers > div \{[^}]*border: 1px solid var\(--line\)/);
    expect(styles("nodes")).not.toMatch(/\.numbers > div \{[^}]*(border: 0|background: none)/);
  });
});

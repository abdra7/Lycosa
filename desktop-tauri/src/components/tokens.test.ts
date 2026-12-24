import { describe, expect, it } from "vitest";

import { tokenCount, tokenDetails } from "./tokens";

const totals = { prompt: 1200, completion: 300, total: 1500, estimated: false, uncounted_turns: 0 };

describe("token counts", () => {
  it("marks an estimate and leaves a real count as it is", () => {
    expect(tokenCount(1500, false)).toBe("1,500");
    expect(tokenCount(1500, true)).toBe("≈ 1,500");
  });

  it("says what a number is made of and what is missing from it", () => {
    expect(tokenDetails(totals)).toBe("Tokens: 1,200 in, 300 out.");
    expect(tokenDetails({ ...totals, estimated: true })).toContain("gave no count, so Lycosa estimated it");
    expect(tokenDetails({ ...totals, uncounted_turns: 1 })).toContain("1 turn has no count and isn't in this number.");
    expect(tokenDetails({ ...totals, uncounted_turns: 3 })).toContain("3 turns have no count and aren't in this number.");
    // some providers give only the sum
    expect(tokenDetails({ ...totals, prompt: 0, completion: 0 })).toBe("Tokens in and out together.");
  });
});

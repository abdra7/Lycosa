// The window for a color of one's own reports every movement (Sprint 21, F-20).
// On 2026-12-26 one choice was saved 31 times in 3 seconds, and then Lycosa's
// limit of requests refused the page.
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ColorPicker } from "../features/workflows/board/color";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const move = (color: string) => fireEvent.change(screen.getByLabelText("Your own color"), { target: { value: color } });

it("hands on one color when the hand rests, and shows each on the way", () => {
  const onChange = vi.fn();
  render(<ColorPicker value={null} onChange={onChange} />);
  for (let i = 10; i < 40; i++) {
    move(`#1122${i}`);
    act(() => void vi.advanceTimersByTime(60));
  }
  expect(onChange).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Your own color")).toHaveValue("#112239");
  act(() => void vi.advanceTimersByTime(1000));
  expect(onChange.mock.calls).toEqual([["#112239"]]);
});

it("doesn't lose the color of somebody who goes on at once", () => {
  const onChange = vi.fn();
  render(<ColorPicker value={null} onChange={onChange} />);
  move("#445566");
  fireEvent.blur(screen.getByLabelText("Your own color")); // a click on Create
  expect(onChange.mock.calls).toEqual([["#445566"]]);
  act(() => void vi.advanceTimersByTime(1000));
  expect(onChange).toHaveBeenCalledTimes(1);
});

it("takes one of the ready colors at once", () => {
  const onChange = vi.fn();
  render(<ColorPicker value={null} onChange={onChange} />);
  move("#445566");
  fireEvent.click(screen.getByRole("button", { name: "Teal" }));
  act(() => void vi.advanceTimersByTime(1000));
  expect(onChange.mock.calls.at(-1)).toEqual(["#2ba8a0"]);
});

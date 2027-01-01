import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { WaitingScreen } from "./WaitingScreen";

describe("WaitingScreen", () => {
  it("is just the web: no logo, no words, no spider", () => {
    const { container } = render(<WaitingScreen />);
    expect(screen.getByRole("status", { name: "Loading" })).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toBe("");
    expect(container.querySelectorAll(".waiting-thread")).toHaveLength(8);
    expect(container.querySelectorAll(".waiting-ring")).toHaveLength(4);
    expect(container.querySelectorAll(".waiting-node")).toHaveLength(8);
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("shows below the web how far the start is, and what it does now", () => {
    render(<WaitingScreen done={60} stage="Starting Qdrant" />);
    expect(screen.getByRole("progressbar", { name: "Starting Lycosa" })).toHaveAttribute("aria-valuenow", "60");
    expect(screen.getByRole("status")).toHaveTextContent("Starting Qdrant");
  });
});

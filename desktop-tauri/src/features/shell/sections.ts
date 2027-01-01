import type { Section } from "../../state/nav";

export const SECTIONS: { id: Section; label: string; icon: string }[] = [
  { id: "nodes", label: "Nodes", icon: "nodes" },
  { id: "tasks", label: "CLI", icon: "terminal" },
  { id: "bots", label: "Bots", icon: "bot" },
  { id: "workflows", label: "Workflows", icon: "workflows" },
  { id: "knowledge", label: "Knowledge", icon: "knowledge" },
];

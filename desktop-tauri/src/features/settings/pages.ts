// The pages of Settings, in the order of the list. Only those with something in them (Sprint 26).

import type { Section } from "../../state/nav";

export interface SettingsPage { id: Section; label: string; help: string; icon: string }

export const SETTINGS: { group: string; pages: SettingsPage[] }[] = [
  { group: "You", pages: [{ id: "appearance", label: "Appearance", help: "Dark or light", icon: "palette" }] },
  { group: "Agents", pages: [{ id: "voice", label: "Voice assistant", help: "Talk to Prince, and what it may do on this computer", icon: "microphone" }] },
  { group: "Workspace", pages: [
    { id: "providers", label: "Providers", help: "Model providers, plans and API keys", icon: "providers" },
    { id: "usage", label: "Usage", help: "Tokens and costs of your models", icon: "usage" },
    { id: "local", label: "This computer", help: "Services, network, local node and data", icon: "computer" },
  ] },
  { group: "System", pages: [
    { id: "admin", label: "Admin", help: "API keys and the audit log", icon: "admin" },
    { id: "about", label: "About", help: "Version, updates, license and links", icon: "info" },
  ] },
];

/** `local`: the app can run a controller on this computer. */
export const settingsFor = (local: boolean) =>
  SETTINGS.map((g) => ({ ...g, pages: g.pages.filter((p) => local || p.id !== "local") }));
const IDS = SETTINGS.flatMap((g) => g.pages.map((p) => p.id));
export const isSettings = (section: Section) => IDS.includes(section);

/** Each word is in the name or in what the page is for. */
export const fitsWords = (words: string, ...texts: string[]) => {
  const all = texts.join(" ").toLowerCase();
  return words.toLowerCase().split(/\s+/).every((w) => all.includes(w));
};

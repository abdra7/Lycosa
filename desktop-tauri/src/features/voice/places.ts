// Where things stand on the pages of Lycosa, and the mouse that goes there (F-68): the user sees
// what the assistant opens, and how. Nothing is clicked for real: the page does it itself.

import { voiceApi } from "../../api/voice";
import type { Section } from "../../state/nav";
import { isSettings } from "../settings/pages";

/** Tabs, headings, and on the board of a workflow its cards and tools. Not its Run: that works. */
const ON_THE_PAGE = ["[role=tab]", "h1", "h2", "h3", "summary", ".card-title", "button.wf-name", ".wf-disc", ".wf-tools button:not(.wf-go)"].map((one) => `main ${one}`).join(",");
const IN_THE_LIST = ".second-panel .panel-row";

/** As one reads it: without its keys, such as Ctrl + K, and for a card only its name. */
function textOf(e: Element): string {
  const copy = e.cloneNode(true) as Element;
  copy.querySelectorAll("kbd, [aria-hidden=true]").forEach((one) => one.remove());
  return (copy.querySelector("bdi") ?? copy.querySelector("strong") ?? copy).textContent ?? "";
}
function nameOf(e: HTMLElement): string {
  const label = e instanceof HTMLInputElement ? e.labels?.[0] : null;
  return ((label ?? e).getAttribute("aria-label") ?? textOf(label ?? e)).replace(/ \(Ctrl .*\)$/, "").trim();
}
const named = (where: string, within: ParentNode = document) => [...within.querySelectorAll<HTMLElement>(where)].map((e) => ({ name: nameOf(e), e })).filter((p) => p.name);

export type Place = ReturnType<typeof named>[number];
/** What the open page has with a name: on it, and in its list beside the left bar. */
export const places = (): Place[] => [...named(ON_THE_PAGE).map((p) => ({ ...p, name: p.e.closest("[data-card]")?.getAttribute("aria-label") ?? p.name })), ...named(IN_THE_LIST)];

const PRESSED = "button:not(.spider-button), summary, [role=tab], input[type=checkbox], input[type=radio]";
const WINDOW = "[aria-modal=true]";
/** The window or menu that lies over the page: then nothing behind it can be pressed. */
const over = () => [...document.querySelectorAll(`${WINDOW}, .menu`)].at(-1);
/** What can be pressed now. Not the title bar, the talk, or the questions that wait for the user. */
export function buttons(): Place[] {
  const top = over();
  return top ? named(PRESSED, top) : named([".top-bar", ".left-bar", ".second-panel", "main", ".right-cards"].flatMap((area) => PRESSED.split(", ").map((one) => `${area} ${one}`)).join(","));
}
/** The name of that window or menu. Null: the page itself. */
export function overName(): string | null {
  const top = over();
  return top ? top.getAttribute("aria-label") ?? document.getElementById(top.getAttribute("aria-labelledby") ?? "")?.textContent ?? "a window" : null;
}

/** An answer to a question of an agent, and a form that the assistant filled in itself. */
export const onlyTheUser = (e: Element) => !!e.closest("[data-only-user], .cli-approval");
/** A way to another place, which changes nothing. */
export const isWay = (e: Element) => e.matches("[role=tab], .panel-row, .bar-item, .panel-back, summary, .top-bar > button");
const OPENS = /^(add|browse|collapse|create an?|expand|find|fit|fold|go|hide|look|more|new|next|open|previous|refresh|search|show|stop|tidy|view|zoom|dark mode|light mode)\b|\b(settings|log|node)$/i;
/** It only opens or shows something, by what it is or by its name. Everything else may change
 * something, so the user says yes first, whatever the model thinks of it. */
export function onlyOpens({ name, e }: Place): boolean {
  if (/^(cancel|close|back)\b/i.test(name) || isWay(e) || e.matches("[aria-haspopup], [aria-expanded]")) return true;
  return !e.closest(WINDOW) && !e.matches("input") && [name, e.title].some((said) => OPENS.test(said));
}
export const isSeen = (e: Element) => middle(e) !== null;

export const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** The line of the list that has this name, once it is there. */
export async function lineOf(name: string): Promise<Element | undefined> {
  for (let tries = 0; tries < 6; tries++) {
    const found = named(IN_THE_LIST).find((p) => p.name === name);
    if (found || (tries > 1 && !document.querySelector(".second-panel"))) return found?.e;
    await wait(150);
  }
  return undefined;
}

/** What opens a page: its button in the left bar, and for one of Settings that of Settings. */
export const buttonOf = (page: Section) => document.querySelector(`[data-page="${isSettings(page) ? "settings" : page}"]`);

/** In points of the screen, from the corner of the page. Null: it isn't to be seen now. */
function middle(e: Element): [number, number] | null {
  const box = e.getBoundingClientRect();
  const [x, y] = [box.left + box.width / 2, box.top + box.height / 2];
  const seen = box.width > 0 && box.height > 0 && x > 0 && y > 0 && x < window.innerWidth && y < window.innerHeight;
  return seen ? [x * window.devicePixelRatio, y * window.devicePixelRatio] : null;
}

/** Lycosa to the front, and the mouse to this, when the assistant may use it. */
export const lead = (to: Element | null | undefined, mouse: boolean) => voiceApi.lead(mouse && to ? middle(to) : null).catch(() => { /* it opens all the same */ });

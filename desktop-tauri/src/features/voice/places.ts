// Where things stand on the pages of Lycosa, and the mouse that goes there (F-68): the user sees
// what the assistant opens, and how. Nothing is clicked for real: the page does it itself.

import { voiceApi } from "../../api/voice";
import type { Section } from "../../state/nav";
import { isSettings } from "../settings/pages";

/** Tabs, headings, and on the board of a workflow its cards and tools. Not its Run: that works. */
const ON_THE_PAGE = ["[role=tab]", "h1", "h2", "h3", "summary", ".card-title", "button.wf-name", ".wf-disc", ".wf-tools button:not(.wf-go)"].map((one) => `main ${one}`).join(",");
const IN_THE_LIST = ".second-panel .panel-row";

const nameOf = (e: Element) => ((e.closest("[data-card]") ?? e).getAttribute("aria-label") ?? e.querySelector("bdi")?.textContent ?? e.textContent ?? "").trim();
const named = (where: string) => [...document.querySelectorAll<HTMLElement>(where)].map((e) => ({ name: nameOf(e), e })).filter((p) => p.name);

export type Place = ReturnType<typeof named>[number];
/** What the open page has with a name: on it, and in its list beside the left bar. */
export const places = (): Place[] => [...named(ON_THE_PAGE), ...named(IN_THE_LIST)];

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

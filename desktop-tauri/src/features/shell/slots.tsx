// Places of the frame that the open page fills: its list beside the left bar, its name in the
// middle of the top bar, and its cards at the right. The page keeps its state and its data; only
// where it draws is the frame's.

import { createContext, useContext, useEffect, type ReactNode } from "react";
import { createPortal } from "react-dom";

import type { BarState } from "../../state/bar";

export interface Slots {
  /** The left bar, for its choice in Settings. */
  bar: BarState;
  onBar: (bar: BarState) => void;
  panel: HTMLElement | null;
  title: HTMLElement | null;
  cards: HTMLElement | null;
  /** What is chosen on the page, in place of the cards. */
  onInspector: (there: boolean) => void;
  /** The page has a list, also while it is hidden. */
  onPanel: (there: boolean) => void;
  /** Something in the list was chosen: over the page, the list goes. */
  chosen: () => void;
  /** Show the list until something in it is chosen. */
  callList: () => void;
}
const Context = createContext<Slots>({ bar: "icons", onBar: () => {}, panel: null, title: null, cards: null, onInspector: () => {}, onPanel: () => {}, chosen: () => {}, callList: () => {} });
export const SlotsProvider = Context.Provider;

/** The list of a page, such as the sessions of the CLI. */
export function SecondPanel({ label, children }: { label: string; children: ReactNode }) {
  const { panel, onPanel } = useContext(Context);
  useEffect(() => { onPanel(true); return () => onPanel(false); }, [onPanel]);
  return panel && createPortal(<section className="panel-page" aria-label={label}>{children}</section>, panel);
}
export const useChosen = () => useContext(Context).chosen;
export const useCallList = () => useContext(Context).callList;
export const useLeftBar = (): [BarState, (bar: BarState) => void] => { const { bar, onBar } = useContext(Context); return [bar, onBar]; };

/** What is open, in the middle of the top bar. */
export function TopTitle({ children }: { children: ReactNode }) {
  const { title } = useContext(Context);
  return title && createPortal(children, title);
}

export function SideCards({ children }: { children: ReactNode }) {
  const { cards } = useContext(Context);
  return cards && createPortal(children, cards);
}

/** Everything about the one thing that is chosen on the page. The frame takes its cards away
 * meanwhile, so that the page keeps its room. */
export function Inspector({ children }: { children: ReactNode }) {
  const { onInspector } = useContext(Context);
  useEffect(() => { onInspector(true); return () => onInspector(false); }, [onInspector]);
  return children;
}

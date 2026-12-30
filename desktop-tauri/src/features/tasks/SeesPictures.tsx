import { Icon } from "../../components/icons";

/** Whether the chosen model can see pictures of web pages (ADR-080), as its provider or
 * its computer says it. null: neither says it, and nothing is guessed. */
export function seesText(sees: boolean | null): string {
  if (sees === null) return "It isn't known whether this model can see pictures. The agent tries it, and the chat tells you if it can't.";
  return sees
    ? "This model can see pictures: an agent can look at web pages with it, not only read them."
    : "This model can't see pictures: with it, an agent reads web pages only as text.";
}

export function SeesPictures({ sees }: { sees: boolean | null }) {
  return <p className="sees-pictures small muted"><Icon name="view" size={16} /> <span>{seesText(sees)}</span></p>;
}

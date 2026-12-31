import { memo, useMemo, type ComponentProps, type CSSProperties } from "react";
import ReactMarkdown, { type Components, type ExtraProps } from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

import { pieces } from "../features/bots/groups/mentions";
import { forReading } from "./answerText";
import { CodeBlock } from "./ui";

type Node = NonNullable<ExtraProps["node"]>;

const BLOCKS = new Set(["p", "ul", "ol", "li", "pre", "blockquote", "table", "thead", "tbody", "tr", "th", "td", "hr", "h1", "h2", "h3", "h4", "h5", "h6"]);
const isBlock = (node: Node["children"][number] | undefined) => !node || (node.type === "element" && BLOCKS.has(node.tagName));

/** Line breaks inside an answer's text are kept (`pre-wrap`), so the ones that
 * only separate two blocks have to go, or each would show as an empty line. */
function withoutBlankText() {
  const clean = (node: { children: Node["children"] }) => {
    node.children = node.children.filter((child, i, all) => !(child.type === "text" && !child.value.trim() && (isBlock(all[i - 1]) || isBlock(all[i + 1]))));
    for (const child of node.children) if (child.type === "element" && child.tagName !== "pre") clean(child);
  };
  return (tree: { children: Node["children"] }) => clean(tree);
}

/** A bot of the group that an answer can name with an @ (ADR-087). */
export interface Person { bot_id: string; name: string; style: CSSProperties }

/** Names after an @ as elements of their own, not inside code. A `bdi` doesn't turn the
 * line around: an Arabic one stays Arabic behind an English name. */
function withNames(people: readonly Person[]) {
  const split = (node: { children: Node["children"] }) => {
    node.children = node.children.flatMap((child): Node["children"] => {
      if (child.type === "element") {
        if (child.tagName !== "code" && child.tagName !== "pre") split(child);
        return [child];
      }
      if (child.type !== "text" || !child.value.includes("@")) return [child];
      return pieces(child.value, people).map((p) => (p.bot === null ? { type: "text", value: p.text } : { type: "element", tagName: "bdi", properties: { dataBot: p.bot }, children: [{ type: "text", value: p.text }] }));
    });
  };
  return () => (tree: { children: Node["children"] }) => split(tree);
}

const textOf = (node: Node | Node["children"][number]): string =>
  node.type === "text" ? node.value : "children" in node ? node.children.map((c) => textOf(c as Node["children"][number])).join("") : "";

const heading = (Tag: "h3" | "h4" | "h5") =>
  function Heading({ children }: ComponentProps<"h3">) {
    return <Tag>{children}</Tag>;
  };

const COMPONENTS: Components = {
  // the page has its own h1 and h2
  h1: heading("h3"),
  h2: heading("h3"),
  h3: heading("h4"),
  h4: heading("h4"),
  h5: heading("h5"),
  h6: heading("h5"),
  // the line break itself is kept in the text
  br: () => null,
  // `dir`: an Arabic list or table starts at the right
  ul: ({ children }) => <ul dir="auto">{children}</ul>,
  ol: ({ children, start }) => <ol dir="auto" start={start}>{children}</ol>,
  blockquote: ({ children }) => <blockquote dir="auto">{children}</blockquote>,
  table: ({ children }) => <div className="answer-table" dir="auto"><table>{children}</table></div>,
  // code, and text that is meant to be copied, stays exactly as written
  pre: ({ node }) => <div className="answer-code" dir="ltr"><CodeBlock text={node ? textOf(node).replace(/\n$/, "") : ""} copyable /></div>,
  // A model can write any address behind any words, so the address is shown
  // and nothing opens from here. Pictures are never loaded: that alone would
  // tell their server that the answer was read.
  a: ({ children, href, node }) => {
    const shown = node ? textOf(node) : "";
    return <span className="answer-link">{children}{href && !sameAddress(shown, href) && <span className="muted"> ({href})</span>}</span>;
  },
  img: ({ alt, src }) => <span className="muted">[{alt || "picture"}{typeof src === "string" && src ? `: ${src}` : ""}]</span>,
};

const bare = (address: string) => address.replace(/^(https?:\/\/|mailto:)/, "").replace(/\/$/, "");
const sameAddress = (shown: string, href: string) => bare(shown) === bare(href);

/** A model's answer as a person reads it: bold text, headings, lists, tables
 * and formulas without the marks (`**`, `##`, `\[`) that models write them with.
 * HTML in an answer is shown as text and never runs. */
export const Answer = memo(function Answer({ text, streaming, className, people }: { text: string; streaming?: boolean; className?: string; /** Bots whose names are shown in their color. */ people?: readonly Person[] }) {
  const named = useMemo(() => people && { plugin: withNames(people), components: { ...COMPONENTS, bdi: ({ children, ...rest }: ComponentProps<"bdi">) => <bdi className="group-name" style={people.find((p) => p.bot_id === (rest as Record<string, unknown>)["data-bot"])?.style}>{children}</bdi> } }, [people]);
  return (
    <div className={`answer${className ? ` ${className}` : ""}`}>
      <ReactMarkdown
        remarkPlugins={[[remarkGfm, { singleTilde: false }], [remarkMath, { singleDollarTextMath: false }]]}
        rehypePlugins={[[rehypeKatex, { output: "mathml", strict: "ignore" }], withoutBlankText, ...(named ? [named.plugin] : [])]}
        components={named ? named.components : COMPONENTS}
      >
        {forReading(text, streaming)}
      </ReactMarkdown>
    </div>
  );
});

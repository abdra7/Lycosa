// Draws the text of a diagram. It is its own file of the build, loaded with the first one.

import mermaid from "mermaid";

// the same in the page and in a saved picture, which can't have the app's own font
const FONT = '"Segoe UI", "Noto Sans Arabic", system-ui, sans-serif';

const color = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
let count = 0;

// A model wrote the text, so nothing in it may do something: no link, no picture from a
// server, no look of its own. `click` of a diagram would take the whole app to a website.
const NEVER = "a, image, script, foreignObject, animate, set";

/** The picture as SVG. It throws when the text has a mistake. */
export async function drawn(text: string, dark: boolean): Promise<string> {
  mermaid.initialize({
    startOnLoad: false, securityLevel: "stricter", linkSchemes: [], imageLabels: false,
    output: { cssVariables: false }, // a saved file looks the same in every program
    secure: ["theme", "themeCSS", "themeVariables", "darkMode", "fontFamily", "altFontFamily", "look"],
    theme: "base", fontFamily: FONT,
    themeVariables: {
      darkMode: dark, background: color("--bg"), primaryColor: color("--primary-light"), primaryTextColor: color("--text"), primaryBorderColor: color("--diagram-line"),
      lineColor: color("--text-2"), edgeLabelBackground: color("--bg"), fontFamily: FONT, fontSize: "14px",
    },
  });
  return harmless((await mermaid.render(`diagram-${++count}`, text)).svg);
}

export function harmless(svg: string): string {
  const page = parsed(svg);
  for (const node of page.querySelectorAll(NEVER)) {
    if (node.localName === "a") node.replaceWith(...node.childNodes); // the words of a link stay
    else node.remove();
  }
  return new XMLSerializer().serializeToString(page);
}

const parsed = (svg: string) => new DOMParser().parseFromString(svg, "image/svg+xml").documentElement as unknown as SVGSVGElement;

/** The line that a mistake is in, when the message names one. */
export const lineOf = (error: unknown) => /on line (\d+)|at line (\d+)/i.exec(error instanceof Error ? error.message : String(error))?.slice(1).find(Boolean) ?? null;

/** The SVG with its own size, for a file. */
export function asFile(svg: string, background: string): { svg: string; width: number; height: number } {
  const page = parsed(svg);
  const [, , width = 0, height = 0] = (page.getAttribute("viewBox") ?? "").split(/[\s,]+/).map(Number);
  page.setAttribute("width", String(Math.ceil(width)));
  page.setAttribute("height", String(Math.ceil(height)));
  page.style.background = background;
  return { svg: new XMLSerializer().serializeToString(page), width, height };
}

const MAX_SIDE = 8_000;

/** The same as a PNG in base64, twice as large so that it is sharp. */
export async function asPng(svg: string, background: string): Promise<string> {
  const file = asFile(svg, background);
  const scale = Math.min(2, MAX_SIDE / Math.max(file.width, file.height, 1));
  const picture = new Image();
  picture.src = `data:image/svg+xml;base64,${inBase64(file.svg)}`;
  await picture.decode();
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(file.width * scale));
  canvas.height = Math.max(1, Math.round(file.height * scale));
  const pen = canvas.getContext("2d")!;
  pen.fillStyle = background;
  pen.fillRect(0, 0, canvas.width, canvas.height);
  pen.drawImage(picture, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/png").split(",")[1]!;
}

export function inBase64(text: string): string {
  let bytes = "";
  for (const b of new TextEncoder().encode(text)) bytes += String.fromCharCode(b);
  return btoa(bytes);
}

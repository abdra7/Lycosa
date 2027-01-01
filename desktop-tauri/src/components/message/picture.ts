// A picture on its way into a message: every one is drawn new, which takes the place and the
// camera out of it, turns it the right way up and makes it small enough to send. What the
// user draws on it goes into its pixels.

import type { Mark, Picture } from "../../api/attachments";

/** Models make larger ones smaller themselves. */
const MAX_SIDE = 2_576;
/** Eight of them fit into what the controller takes of one message. */
const MAX_BYTES = 2.5 * 1024 * 1024;
export const ACCEPTED = "image/png,image/jpeg,image/gif,image/webp";

const BEGINNINGS: [string, string][] = [["iVBORw0KGg", "image/png"], ["/9j/", "image/jpeg"], ["R0lGOD", "image/gif"], ["UklGR", "image/webp"]];
/** What it really is, whatever its name says. */
export const typeOf = (base64: string) => BEGINNINGS.find(([begin]) => base64.startsWith(begin))?.[1] ?? null;
export const srcOf = (base64: string) => `data:${typeOf(base64) ?? "image/png"};base64,${base64}`;

const readBase64 = (blob: Blob) => new Promise<string>((done, failed) => {
  const reader = new FileReader();
  reader.onload = () => done(String(reader.result).split(",")[1] ?? "");
  reader.onerror = () => failed(reader.error);
  reader.readAsDataURL(blob);
});

export const loadImage = (base64: string) => new Promise<HTMLImageElement>((done, failed) => {
  const image = new Image();
  image.onload = () => done(image);
  image.onerror = () => failed(new Error("This picture can't be opened"));
  image.src = srcOf(base64);
});

/** Drawn new, in a size and quality that can be sent. A photo stays one; a screen stays sharp
 * as long as it fits. */
async function pressed(photo: boolean, width: number, height: number, draw: (on: CanvasRenderingContext2D) => void): Promise<string> {
  const ways: [string, number?][] = [...(photo ? [] : [["image/png"] as [string]]), ["image/jpeg", 0.92], ["image/jpeg", 0.8]];
  for (let scale = Math.min(1, MAX_SIDE / Math.max(width, height)); ; scale *= 0.75) {
    for (const [type, quality] of ways) {
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      const on = canvas.getContext("2d")!;
      if (type === "image/jpeg") { on.fillStyle = "#fff"; on.fillRect(0, 0, canvas.width, canvas.height); }
      on.scale(canvas.width / width, canvas.height / height);
      draw(on);
      const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, type, quality));
      if (!blob) throw new Error("This picture can't be opened");
      if (blob.size <= MAX_BYTES) return readBase64(blob);
    }
  }
}

/** A file that was chosen, pasted or dropped. */
export async function asPicture(file: File): Promise<Picture> {
  const type = typeOf(await readBase64(file.slice(0, 12)));
  if (!type) throw new Error(`${file.name || "This file"} isn't a PNG, JPEG, GIF or WebP picture`);
  const image = await createImageBitmap(file.slice(0, file.size, type)).catch(() => { throw new Error(`${file.name} can't be opened`); });
  const data = await pressed(type === "image/jpeg", image.width, image.height, (on) => on.drawImage(image, 0, 0));
  image.close();
  return { name: file.name, data };
}

/** A name that the message doesn't have yet, without what would end its brackets. */
export function freeName(wanted: string, taken: readonly string[]): string {
  // eslint-disable-next-line no-control-regex
  const name = wanted.replace(/[[\]\x00-\x1f\x7f]/g, "").slice(-100).trim() || "picture.png";
  const [, first, ending] = /^(.*?)(\.[^.]*)?$/.exec(name)!;
  for (let n = 1; ; n++) {
    const free = n === 1 ? name : `${first}-${n}${ending ?? ""}`;
    if (!taken.includes(free)) return free;
  }
}

/** As PNG, the only kind that the clipboard and the save dialog take. */
export async function asPng(base64: string): Promise<string> {
  if ((typeOf(base64) ?? "image/png") === "image/png") return base64;
  const image = await loadImage(base64);
  const canvas = Object.assign(document.createElement("canvas"), { width: image.naturalWidth, height: image.naturalHeight });
  canvas.getContext("2d")!.drawImage(image, 0, 0);
  return canvas.toDataURL("image/png").split(",")[1]!;
}

// --- drawing on it ----------------------------------------------------------------------

/** Wide enough to be seen when a model makes the picture smaller. */
export const lineOf = (width: number, height: number) => Math.max(3, Math.max(width, height) / 200);

export function paint(on: CanvasRenderingContext2D, marks: readonly Mark[], line: number) {
  on.lineCap = on.lineJoin = "round";
  for (const { tool, color, points } of marks) {
    const [x, y] = points[0]!;
    const [toX, toY] = points[points.length - 1]!;
    on.globalCompositeOperation = tool === "erase" ? "destination-out" : "source-over";
    on.strokeStyle = color;
    on.lineWidth = tool === "erase" ? line * 5 : line;
    on.beginPath();
    if (tool === "box") on.rect(Math.min(x, toX), Math.min(y, toY), Math.abs(toX - x), Math.abs(toY - y));
    else if (tool === "circle") on.ellipse((x + toX) / 2, (y + toY) / 2, Math.abs(toX - x) / 2, Math.abs(toY - y) / 2, 0, 0, 2 * Math.PI);
    else {
      on.moveTo(x, y);
      if (tool === "arrow") on.lineTo(toX, toY);
      else for (const [px, py] of points.length > 1 ? points.slice(1) : [[x, y] as const]) on.lineTo(px, py);
      if (tool === "arrow") {
        const back = Math.atan2(y - toY, x - toX);
        const head = Math.min(line * 5, Math.hypot(toX - x, toY - y));
        for (const turn of [-0.5, 0.5]) { on.moveTo(toX, toY); on.lineTo(toX + head * Math.cos(back + turn), toY + head * Math.sin(back + turn)); }
      }
    }
    on.stroke();
  }
  on.globalCompositeOperation = "source-over";
}

/** The same picture with its marks in the pixels, or as it was before without any. */
export async function withMarks(picture: Picture, marks: Mark[]): Promise<Picture> {
  const before = picture.drawn?.on ?? picture.data;
  if (!marks.length) return { name: picture.name, data: before };
  const image = await loadImage(before);
  const [width, height] = [image.naturalWidth, image.naturalHeight];
  // erasing takes marks away, never the picture: so they have a sheet of their own
  const sheet = Object.assign(document.createElement("canvas"), { width, height });
  paint(sheet.getContext("2d")!, marks, lineOf(width, height));
  const data = await pressed(typeOf(before) === "image/jpeg", width, height, (on) => { on.drawImage(image, 0, 0); on.drawImage(sheet, 0, 0); });
  return { name: picture.name, data, drawn: { on: before, marks } };
}

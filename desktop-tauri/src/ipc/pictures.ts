import { transport } from "./transport";

/** Save a picture where the user chooses. The Rust side opens the dialog and writes only a
 * PNG; the webview never learns or names a path. False: the user closed the dialog. */
export async function savePicture(line: string, base64: string): Promise<boolean> {
  return transport().invoke<boolean>("save_picture", { line, base64 });
}

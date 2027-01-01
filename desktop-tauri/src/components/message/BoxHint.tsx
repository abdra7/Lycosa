/** What the keys of a box do now. `steers`: an agent at work can read a message in between. */
export function BoxHint({ busy, steers, idle = "Shift + Enter for a new line." }: { busy: boolean; steers: boolean; idle?: string }) {
  return <span className="small muted grow">{!busy ? idle : <><kbd>Enter</kbd> send when it is done{steers && <> <kbd>Ctrl + Enter</kbd> tell it now</>}</>}</span>;
}

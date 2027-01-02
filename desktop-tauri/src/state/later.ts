import { useEffect, useState } from "react";

/** The text once the typing rests for a moment, not with every letter. */
export function useLater(text: string) {
  const [later, setLater] = useState(text);
  useEffect(() => { const wait = setTimeout(() => setLater(text), 250); return () => clearTimeout(wait); }, [text]);
  return later;
}

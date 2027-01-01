import { useEffect, useState, type RefObject } from "react";

/** A long chat asks for a picture only when it comes into view. */
export function useSeen(place: RefObject<HTMLElement | null>) {
  const [seen, setSeen] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (seen || !place.current) return;
    const watch = new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) setSeen(true); }, { rootMargin: "300px" });
    watch.observe(place.current);
    return () => watch.disconnect();
  }, [seen, place]);
  return seen;
}

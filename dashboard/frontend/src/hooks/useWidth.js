import { useEffect, useRef, useState } from "react";

/** The width in px of the element that takes the ref; `initial` until it is measured. */
export default function useWidth(initial) {
  const ref = useRef(null);
  const [width, setWidth] = useState(initial);
  useEffect(() => {
    if (!ref.current) return undefined;
    const observer = new ResizeObserver(([entry]) =>
      setWidth(Math.round(entry.contentRect.width) || initial),
    );
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [initial]);
  return [ref, width];
}

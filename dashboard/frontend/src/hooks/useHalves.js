import { useMemo } from "react";
import { useResource } from "../services/resources.js";
import { useDepth } from "./useAccess.js";

/**
 * An answer in two halves: the public one, then the whole of it once the plan opens `feature`. The first stays on screen
 * while the second comes, and in its place when it fails.
 */
export function useHalves(feature, resource, half, enabled) {
  const { open, depth } = useDepth(feature);
  const plain = useResource(...resource(""), enabled);
  const whole = useResource(...resource(depth || "full"), enabled && !!depth);
  const selected =
    depth &&
    !whole.error &&
    (whole.value != null || (whole.loading && plain.value == null))
      ? whole
      : plain;
  const { value } = selected;
  return {
    ...selected,
    value: useMemo(() => (open ? value : half(value)), [open, value, half]),
  };
}

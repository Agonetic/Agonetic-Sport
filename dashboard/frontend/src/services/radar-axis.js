/** A tap fires hover and focus before the click. Only a mouse or visible keyboard focus opens an axis in advance. */
export function radarAxis(key, active, select) {
  const toggle = () => select(active ? null : key);
  return {
    tabIndex: 0,
    role: "button",
    "aria-pressed": active,
    "data-radar-axis": key,
    onPointerEnter(event) {
      if (event.pointerType === "mouse") select(key);
    },
    onFocus(event) {
      if (event.currentTarget.matches(":focus-visible")) select(key);
    },
    onClick: toggle,
    onKeyDown(event) {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      if (!event.repeat) toggle();
    },
  };
}

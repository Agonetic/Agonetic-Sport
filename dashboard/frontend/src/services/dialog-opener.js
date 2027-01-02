/**
 * What a dialog may give the focus back to; to be read just before it opens.
 * Safari gives a tapped button no focus: the block around it that can hold it has it instead (<main>, a tab's panel).
 * A closed dialog would give it back to that block, and the whole page would be framed as if a keyboard had reached it.
 */
export function dialogOpener() {
  const held = document.activeElement;
  if (!held?.matches?.("main,[role=tabpanel]")) return held;
  held.blur();
  return null;
}

export function closeOnBackdrop(close) {
  return (event) => {
    if (event.target !== event.currentTarget) return;
    const box = event.currentTarget.getBoundingClientRect();
    if (
      event.clientX < box.left ||
      event.clientX > box.right ||
      event.clientY < box.top ||
      event.clientY > box.bottom
    )
      close();
  };
}

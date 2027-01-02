/** Compile a fresh Open Graph card for each scenario. */
export async function loadCard(compile) {
  const brandMark = await import("../../dashboard/frontend/src/brand-mark.js");
  const format = await import("../../dashboard/frontend/src/services/format.js");
  return compile("server/og-cards.jsx", {
    "../brand-mark.js": brandMark,
    "../services/format.js": format,
  });
}

export const walkText = (node) => {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(walkText).join(" ");
  if (typeof node.type === "function") return walkText(node.type(node.props));
  return walkText(node.props?.children);
};

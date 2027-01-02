import { compile, React, src } from "./render-component.mjs";

export const insightImports = [
  "./public-half.js", "./club-analysis.js", "./match-preview.js", "./format.js", "./grades.js",
];

// Each fixture controls when the hook starts its read and what useResource returns.
export async function matchImports(resources, depth) {
  const react = { ...React, useMemo: (make) => make() };
  const halves = await compile("hooks/useHalves.js", {
    react,
    "../services/resources.js": resources,
    ...(depth !== undefined && { "./useAccess.js": { useDepth: () => ({ open: true, depth }) } }),
  });
  return async (...others) => {
    const stubs = { react, "./resources.js": resources, "../hooks/useHalves.js": halves };
    for (const name of ["./resource-cache.js", ...others]) stubs[name] = await src(`services/${name}`);
    return stubs;
  };
}

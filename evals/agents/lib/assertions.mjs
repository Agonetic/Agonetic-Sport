// Use the same Babel parser as the JSX probes. V8 and Babel both use UTF-16 offsets.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const load = createRequire(new URL("../../../dashboard/package.json", import.meta.url));
const { parseSync, traverse } = load("next/dist/compiled/babel/core");

function assertions(source) {
  const calls = [];
  const tree = parseSync(source, { babelrc: false, configFile: false });
  traverse(tree, {
    CallExpression({ node }) {
      const { callee, start, end, loc } = node;
      if (callee.name === "assert" || callee.object?.name === "assert")
        calls.push({
          start, line: loc.start.line - 1, column: loc.start.column,
          text: source.slice(start, end),
        });
    },
  });
  return calls;
}

const [base, tip] = JSON.parse(readFileSync(0, "utf8"));
const previous = assertions(base).map(({ text }) => text);
const added = assertions(tip).filter(({ text }) => {
  const i = previous.indexOf(text);
  if (i < 0) return true;
  previous.splice(i, 1);
  return false;
});
console.log(JSON.stringify(added));

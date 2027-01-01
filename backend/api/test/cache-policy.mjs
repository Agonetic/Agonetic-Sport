import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

export const TEMPLATE = readFileSync(new URL("../../../infra/aws/api.yaml", import.meta.url), "utf8");
// AWS's managed policies on the image copies (CachingOptimized) and the status page (CachingDisabled).
const MANAGED = { "658327ea-f89d-4fab-a63d-7e88639e58f6": [1, 86400, 31536000], "4135ea2d-6df8-44a3-9df3-4b5a84be39ad": [0, 0, 0] };

/** A cache policy of the template by its resource name: [MinTTL, DefaultTTL, MaxTTL]. */
export function policy(ref) {
  if (MANAGED[ref]) return MANAGED[ref];
  const name = ref.replace(/^!Ref /, "");
  const block = new RegExp(`\\n  ${name}:\\n    Type: AWS::CloudFront::CachePolicy\\n((?:    .*\\n)+)`).exec(TEMPLATE);
  assert.ok(block, `cache policy ${name}`);
  return ["MinTTL", "DefaultTTL", "MaxTTL"].map((k) => Number(new RegExp(`\\n        ${k}: (\\d+)\\n`).exec("\n" + block[1])[1]));
}

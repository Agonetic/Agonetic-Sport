import { after, before } from "node:test";
import pg from "pg";

const ownerClient = () => new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });

// Register after context.mjs so the suite's clone is ready before the owner connects.
export function registerOwner(skip, receive) {
  let owner;
  before(async () => {
    if (skip) return;
    owner = ownerClient();
    receive(owner);
    await owner.connect();
  });
  after(() => owner?.end());
}

// Open only after context.mjs has cloned this suite's database.
export async function openOwner() {
  const client = ownerClient();
  await client.connect();
  return client;
}

export async function asOwner(run) {
  const client = await openOwner();
  try {
    return await run(client);
  } finally {
    await client.end();
  }
}

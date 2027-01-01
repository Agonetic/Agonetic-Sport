import pg from "pg";

// Open only after context.mjs has cloned this suite's database.
export async function openOwner() {
  const client = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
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

// OpenAI's proof that this domain is ours, asked for when the ChatGPT plugin is submitted (plugins/README.md): the token
// it gives, as text. Without the setting, the address does not exist.
export const dynamic = "force-dynamic";

export function GET() {
  const token = process.env.OPENAI_APPS_CHALLENGE?.trim();
  return token
    ? new Response(token, {
        headers: { "content-type": "text/plain", "cache-control": "no-store" },
      })
    : new Response("Not found", { status: 404 });
}

import type { NextRequest } from "next/server";

// The browser talks to one origin only, so the session cookie never has to cross origins.
// The address is read at run time: the same image works in every environment.
const FORWARDED = [
  "accept", "content-type", "cookie", "origin", "x-csrf-token", "x-forwarded-for",
  "x-github-delivery", "x-github-event", "x-hub-signature-256",
];
const RETURNED = ["cache-control", "content-type", "retry-after", "x-content-type-options"];

async function forward(request: NextRequest): Promise<Response> {
  const { pathname, search } = request.nextUrl;
  const target = new URL(process.env.SYNAPSE_API_URL ?? "http://127.0.0.1:8000");
  target.pathname = pathname;
  target.search = search;
  const headers = new Headers();
  for (const name of FORWARDED) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  let reply: Response;
  try {
    reply = await fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? await request.arrayBuffer() : undefined,
      redirect: "manual",
      cache: "no-store",
      signal: request.signal,
    });
  } catch {
    return Response.json({ error: { code: "unavailable" } }, { status: 503 });
  }
  const out = new Headers();
  for (const name of RETURNED) {
    const value = reply.headers.get(name);
    if (value !== null) out.set(name, value);
  }
  for (const cookie of reply.headers.getSetCookie()) out.append("set-cookie", cookie);
  return new Response(reply.body, { status: reply.status, headers: out });
}

export {
  forward as DELETE, forward as GET, forward as PATCH, forward as POST, forward as PUT,
};

import type { components } from "./schema";

export type Schemas = components["schemas"];
export type Session = Schemas["SessionInfo"];
export type Role = Schemas["Membership"]["role"];
export type Summary = Schemas["DecisionSummary"];
export type Detail = Schemas["DecisionDetail"];
export type Passage = Schemas["Passage-Output"];
export type Evidence = Schemas["Evidence"];
export type Reply = Schemas["Reply"];

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string) {
    super(code);
  }
}

let csrfToken = "";
export function rememberCsrfToken(token: string) {
  csrfToken = token;
}

type Options = { method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE"; body?: unknown; signal?: AbortSignal };

export async function api<T>(path: string, { method = "GET", body, signal }: Options = {}): Promise<T> {
  let reply: Response;
  try {
    reply = await fetch(`/api${path}`, {
      method,
      signal,
      headers: {
        accept: "application/json",
        ...(body === undefined ? {} : { "content-type": "application/json" }),
        ...(method === "GET" ? {} : { "x-csrf-token": csrfToken }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError(0, "unavailable");
  }
  if (!reply.ok) {
    const data: unknown = await reply.json().catch(() => null);
    const code = (data as { error?: { code?: unknown } } | null)?.error?.code;
    throw new ApiError(reply.status, typeof code === "string" ? code : "unavailable");
  }
  return (reply.status === 204 || reply.status === 202 && reply.headers.get("content-length") === "0"
    ? undefined
    : await reply.json()) as T;
}

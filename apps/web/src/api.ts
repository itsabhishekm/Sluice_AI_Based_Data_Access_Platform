// One place that talks to the API. Errors always arrive in the shared shape from Part 2.
export type ApiError = { code: string; message: string; detail: Record<string, unknown>; request_id: string | null };

export class ApiFailure extends Error {
  constructor(public status: number, public error: ApiError) {
    super(error.message);
  }
}

export async function api<T>(path: string, opts: { method?: string; body?: unknown; token?: string; idempotencyKey?: string } = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (opts.token) headers.Authorization = `Bearer ${opts.token}`;
  if (opts.idempotencyKey) headers["Idempotency-Key"] = opts.idempotencyKey;
  const res = await fetch(path, { method: opts.method ?? (opts.body ? "POST" : "GET"), headers, body: opts.body ? JSON.stringify(opts.body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const error: ApiError = data?.error ?? { code: "unknown", message: res.statusText, detail: {}, request_id: null };
    throw new ApiFailure(res.status, error);
  }
  return data as T;
}

// What a person should read for each error code. Guardrail codes get their own wording.
const MESSAGES: Record<string, string> = {
  unauthenticated: "Please sign in again.",
  forbidden: "Your role cannot do that.",
  no_grant: "You do not have access to that data yet. Request access first.",
  enforced: "This account is suspended. Contact an administrator.",
  request_open: "You already have an open request.",
  email_taken: "An account with this email already exists. Log in instead.",
  rate_limited: "Too many requests. Please wait a moment.",
  upstream_unavailable: "A service is not available right now. Try again shortly.",
  prompt_injection: "Sorry, this message can't be processed because it appears to change how the assistant works. I'm happy to help with any other question about the platform.",
  row_request: "Visitors can ask what data exists, but not see data rows.",
  role_escape: "That action is outside what your role can do.",
  column_not_allowed: "That query reads a column you are not allowed to read.",
  table_not_granted: "That query reads a table you have no grant for.",
  not_select: "Only read-only SELECT queries are allowed.",
  unsafe_function: "That query uses a function that is not allowed.",
  pii_in_output: "The answer was withheld because it looked like it contained data values.",
};

export function explain(e: unknown): string {
  if (e instanceof ApiFailure) {
    const inner = e.error.detail?.code as string | undefined;
    return MESSAGES[inner ?? ""] ?? MESSAGES[e.error.code] ?? e.error.message;
  }
  return "Something went wrong. Please try again.";
}

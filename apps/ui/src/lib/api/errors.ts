function field(error: unknown, name: string): unknown {
  return typeof error === "object" && error !== null
    ? (error as Record<string, unknown>)[name]
    : undefined;
}

/** The cause a student reads: Core's `detail` (a string, or the first `msg` of FastAPI's list),
 * or the message of a thrown error such as `UNREACHABLE`. */
export function message(error: unknown, fallback: string): string {
  const detail = field(error, "detail");
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const first = field(detail[0], "msg");
    if (typeof first === "string") return first;
  }
  return error instanceof Error ? error.message : fallback;
}

/** Core's machine-readable `code` on an error body, when it sends one. */
export function errorCode(error: unknown): string | undefined {
  const code = field(error, "code");
  return typeof code === "string" ? code : undefined;
}

/** What Core answered; a refusal is thrown with its cause, or `fallback`. */
export function unwrap<T>(answer: { data?: T; error?: unknown }, fallback: string): T {
  if (answer.error) throw new Error(message(answer.error, fallback));
  return answer.data as T;
}

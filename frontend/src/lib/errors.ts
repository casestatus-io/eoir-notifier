/** Return the HTTP status of an API error, or undefined when the server wasn't reached. */
export function statusOf(error: unknown): number | undefined {
  const code = (error as { status_code?: unknown } | null)?.status_code;
  return typeof code === "number" ? code : undefined;
}

/** Return an API error's detail, else a generic message. */
export function errorMessage(error: unknown): string {
  const detail = (error as { detail?: unknown } | null)?.detail;
  return typeof detail === "string" ? detail : "Request failed";
}

/** Whether an error means the API can't be reached, rather than a refusal. */
export function isDisconnect(error: unknown): boolean {
  const status = statusOf(error);
  return status === undefined || status >= 500;
}

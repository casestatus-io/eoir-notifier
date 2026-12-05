import { QueryCache, QueryClient } from "@tanstack/react-query";
import { onRunTransition } from "./api/queries";

/** Return the HTTP status of an API error, or undefined when the server wasn't reached. */
export function statusOf(error: unknown): number | undefined {
  const code = (error as { status_code?: unknown } | null)?.status_code;
  return typeof code === "number" ? code : undefined;
}

/** Whether an error means the API can't be reached, rather than a refusal. */
export function isDisconnect(error: unknown): boolean {
  const status = statusOf(error);
  return status === undefined || status >= 500;
}

export function createQueryClient(): QueryClient {
  const queryClient: QueryClient = new QueryClient({
    queryCache: new QueryCache({ onSuccess: onRunTransition(() => queryClient) }),
    defaultOptions: {
      queries: {
        // a 4xx is final; polling retries the rest soon enough
        retry: (count, error) => isDisconnect(error) && count < 1,
      },
    },
  });
  return queryClient;
}

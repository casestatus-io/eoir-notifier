import { QueryCache, QueryClient } from "@tanstack/react-query";
import { onRunTransition } from "./api/queries";
import { isDisconnect } from "./lib/errors";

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

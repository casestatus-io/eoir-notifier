import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useSyncExternalStore } from "react";
import { isDisconnect } from "../queryClient";

/** Whether the latest fetch of any query failed to reach the API. */
export function useDisconnected(): boolean {
  const cache = useQueryClient().getQueryCache();
  const subscribe = useCallback((onChange: () => void) => cache.subscribe(onChange), [cache]);
  const snapshot = useCallback(
    () =>
      cache
        .getAll()
        .some(
          (q) => q.state.status === "error" && q.state.errorUpdatedAt >= q.state.dataUpdatedAt && isDisconnect(q.state.error),
        ),
    [cache],
  );
  return useSyncExternalStore(subscribe, snapshot);
}

import {
  matchQuery,
  type Query,
  type QueryClient,
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  cancelRunMutation,
  getRunOptions,
  getRunQueryKey,
  getRunStatsOptions,
  getRunStatsQueryKey,
  getScheduleOptions,
  getScheduleQueryKey,
  getSystemOptions,
  getSystemQueryKey,
  listRunsOptions,
  listRunsQueryKey,
  listSheetsOptions,
  listSheetsQueryKey,
  refreshSheetCountsMutation,
  retryFailedSheetsMutation,
  retrySheetMutation,
  startRunMutation,
  updateScheduleMutation,
} from "./gen/@tanstack/react-query.gen";
import type { ListRunsResponse, RunDetail } from "./gen";
import { useToast } from "../components/Toast";
import { errorMessage } from "../lib/errors";
import { isActive } from "../lib/runs";

const POLL_MS = 2_000;
// notices a scheduled run starting
const IDLE_POLL_MS = 30_000;
// invalidated when a run starts or ends, or by their own mutations
const STALE_MS = 5 * 60_000;

const pollRuns = (data: ListRunsResponse | undefined) => (data?.active ? POLL_MS : IDLE_POLL_MS);

export const runsQuery = () =>
  queryOptions({ ...listRunsOptions(), refetchInterval: (query) => pollRuns(query.state.data) });

export const runQuery = (id: number) =>
  queryOptions({
    ...getRunOptions({ path: { run_id: id } }),
    refetchInterval: (query) => (query.state.data && isActive(query.state.data.status) ? POLL_MS : false),
  });

export const statsQuery = () => ({ ...getRunStatsOptions(), staleTime: STALE_MS });
export const sheetsQuery = () => ({ ...listSheetsOptions(), staleTime: STALE_MS });
export const scheduleQuery = () => ({ ...getScheduleOptions(), staleTime: STALE_MS });
export const systemQuery = () => ({ ...getSystemOptions(), staleTime: STALE_MS });

const hasActive = (data: ListRunsResponse) => data.active != null;

const ACTIVE_REASON = "A run is already active";

/** Return props that disable a run-starting button while a run is active or `pending`. */
export function useRunBlocked(pending = false): { disabled: boolean; title: string | undefined } {
  // `active` comes back whatever the limit
  const blocked =
    useQuery({
      ...listRunsOptions({ query: { limit: 1 } }),
      refetchInterval: (query) => pollRuns(query.state.data),
      select: hasActive,
    }).data ?? false;
  return { disabled: blocked || pending, title: blocked ? ACTIVE_REASON : undefined };
}

/** Return a QueryCache `onSuccess` that refreshes what a run changes when one starts or ends. */
export function onRunTransition(getClient: () => QueryClient) {
  let activeId: number | null | undefined;
  return (data: unknown, query: Query<unknown, unknown, unknown>) => {
    if (!matchQuery({ queryKey: listRunsQueryKey() }, query)) return;
    const id = (data as ListRunsResponse).active?.id ?? null;
    const previous = activeId;
    activeId = id;
    if (previous === undefined || previous === id) return;
    const client = getClient();
    for (const queryKey of [
      listRunsQueryKey(),
      getRunStatsQueryKey(),
      listSheetsQueryKey(),
      getScheduleQueryKey(),
      getSystemQueryKey(),
      ...(previous === null ? [] : [getRunQueryKey({ path: { run_id: previous } })]),
    ]) {
      client.invalidateQueries({ queryKey, exact: true });
    }
  };
}

/** Return an `onSuccess` that caches a returned run and toasts `message`. */
function useStoreRun(message: string) {
  const queryClient = useQueryClient();
  const toast = useToast();
  return (run: RunDetail) => {
    queryClient.setQueryData(getRunQueryKey({ path: { run_id: run.id } }), run);
    toast(message);
    return queryClient.invalidateQueries({ queryKey: listRunsQueryKey() });
  };
}

export const useStartRun = () => useMutation({ ...startRunMutation(), onSuccess: useStoreRun("Run started") });
export const useCancelRun = () => useMutation({ ...cancelRunMutation(), onSuccess: useStoreRun("Cancelling run") });
export const useRetrySheet = () => useMutation({ ...retrySheetMutation(), onSuccess: useStoreRun("Retry started") });
export const useRetryFailed = () =>
  useMutation({ ...retryFailedSheetsMutation(), onSuccess: useStoreRun("Retrying failed sheets") });

export function useSetPaused() {
  const queryClient = useQueryClient();
  const toast = useToast();
  return useMutation({
    ...updateScheduleMutation(),
    onSuccess: (schedule) => {
      queryClient.setQueryData(getScheduleQueryKey(), schedule);
      toast(schedule.paused ? "Schedules paused" : "Schedules resumed");
      return queryClient.invalidateQueries({ queryKey: getSystemQueryKey() });
    },
    // callers show no inline error
    onError: (error) => toast(errorMessage(error), "danger"),
  });
}

export function useRefreshCounts() {
  const queryClient = useQueryClient();
  const toast = useToast();
  return useMutation({
    ...refreshSheetCountsMutation(),
    onSuccess: (page) => {
      queryClient.setQueryData(listSheetsQueryKey(), page);
      toast("Counts refreshed");
      // total cases sums sheet counts
      return queryClient.invalidateQueries({ queryKey: getRunStatsQueryKey() });
    },
    onError: (error) => toast(errorMessage(error), "danger"),
  });
}

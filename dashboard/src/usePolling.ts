import { useEffect, useState } from "react";
import { ApiError, getMonitoring } from "./api";

export type Resource<T> = { data: T | null; error: string | null; loading: boolean; updated: Date | null };
const initial = { data: null, error: null, loading: true, updated: null };
export const POLL_MS = 10_000;

// One request in flight at a time. Changes to path/session cancel stale responses.
// A failed poll retains the last successful snapshot, with an explicit error.
export function usePolling<T>(
  token: string, path: string, onUnauthorized: () => void, refresh: number,
): Resource<T> {
  const [state, setState] = useState<Resource<T> & { path: string }>({ ...initial, path });
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    setState({ ...initial, path });
    async function poll() {
      try {
        const data = await getMonitoring<T>(token, path, controller.signal);
        if (!controller.signal.aborted) setState({ path, data, error: null, loading: false, updated: new Date() });
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) {
          onUnauthorized();
          return;
        }
        setState(previous => ({
          ...previous, path, loading: false, error: error instanceof ApiError ? error.message : "Request failed.",
        }));
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, POLL_MS);
    }
    void poll();
    return () => {
      controller.abort();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [token, path, onUnauthorized, refresh]);
  return state.path === path ? state : initial;
}

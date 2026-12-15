import { useCallback, useEffect, useRef } from "react";

/**
 * Poll a read-only request on a fixed delay, safely.
 *
 * One timer per mounted poller, never an overlapping request, and a response that arrives
 * after the poller was replaced or unmounted is dropped. A failure backs the delay off up to a
 * ceiling and is reported, and the next success returns to the normal delay.
 */
export function usePoll<T>(
  fetcher: () => Promise<T>,
  onResult: (value: T) => void,
  options: { enabled: boolean; key: string; interval?: number; maxDelay?: number; onError?: (error: unknown, failures: number) => void },
) {
  const fetchRef = useRef(fetcher);
  const resultRef = useRef(onResult);
  const errorRef = useRef(options.onError);
  fetchRef.current = fetcher;
  resultRef.current = onResult;
  errorRef.current = options.onError;
  const trigger = useRef<() => void>(() => undefined);
  const { enabled, key, interval = 3000, maxDelay = 30000 } = options;

  useEffect(() => {
    if (!enabled) {
      trigger.current = () => undefined;
      return;
    }
    let live = true;
    let busy = false;
    let failures = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      if (!live) return;
      const delay = Math.min(interval * 2 ** failures, maxDelay);
      timer = setTimeout(tick, delay);
    };
    async function tick() {
      if (!live || busy) return;
      busy = true;
      if (timer) clearTimeout(timer);
      try {
        const value = await fetchRef.current();
        if (!live) return;
        failures = 0;
        resultRef.current(value);
      } catch (error) {
        if (!live) return;
        failures += 1;
        errorRef.current?.(error, failures);
      } finally {
        busy = false;
        schedule();
      }
    }
    trigger.current = () => void tick();
    schedule();
    return () => {
      live = false;
      if (timer) clearTimeout(timer);
      trigger.current = () => undefined;
    };
  }, [enabled, key, interval, maxDelay]);

  /** Poll now instead of waiting for the timer. Ignored while a request is already running. */
  return useCallback(() => trigger.current(), []);
}

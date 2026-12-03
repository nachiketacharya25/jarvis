// A tiny external store: one immutable state object, selector subscriptions via useSyncExternalStore.
import { useSyncExternalStore } from "react";

export type Store<S> = {
  get: () => S;
  set: (fn: (s: S) => S) => void;
  subscribe: (fn: () => void) => () => void;
};

export function createStore<S>(initial: S): Store<S> {
  let state = initial;
  const subs = new Set<() => void>();
  return {
    get: () => state,
    set(fn) {
      const next = fn(state);
      if (next === state) return;
      state = next;
      subs.forEach((f) => f());
    },
    subscribe(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
  };
}

export function useStore<S, T>(store: Store<S>, select: (s: S) => T): T {
  return useSyncExternalStore(store.subscribe, () => select(store.get()), () => select(store.get()));
}

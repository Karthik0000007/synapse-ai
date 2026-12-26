"use client";

import { usePathname, useRouter } from "next/navigation";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api, ApiError, rememberCsrfToken, type Role, type Session } from "@/api/client";
import type { AppLocale } from "@/i18n";
import { Failure, Loading } from "./ui";

type Value = { session: Session; locale: AppLocale; setSession: (s: Session) => void };
const SessionContext = createContext<Value | null>(null);

export function useSession(): Value {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession needs a SessionGate");
  return value;
}

const RANK: Record<Role, number> = { member: 0, reviewer: 1, admin: 2 };

/** For showing or hiding controls only. The API checks the role again for every request. */
export function useCan(least: Role): boolean {
  const role = useSession().session.organization?.role;
  return role !== undefined && RANK[role] >= RANK[least];
}

export function SessionGate({ locale, children }: { locale: AppLocale; children: ReactNode }) {
  const [session, set] = useState<Session | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const router = useRouter();
  const pathname = usePathname();

  const setSession = useCallback((s: Session) => {
    rememberCsrfToken(s.csrf_token);
    set(s);
  }, []);

  useEffect(() => {
    const abort = new AbortController();
    api<Session>("/session", { signal: abort.signal }).then(setSession, (e: unknown) => {
      if (abort.signal.aborted || !(e instanceof ApiError)) return;
      if (e.status === 401) router.replace(`/${locale}/login?next=${encodeURIComponent(pathname)}`);
      else setError(e);
    });
    return () => abort.abort();
    // Once per visit. Later requests notice an expired session themselves.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (error) return <main className="page"><Failure error={error} /></main>;
  if (!session) return <main className="page"><Loading /></main>;
  return <SessionContext value={{ session, locale, setSession }}>{children}</SessionContext>;
}

type Loaded<T> = { data: T | null; error: ApiError | null; loading: boolean; reload: () => void };

/** Loads `path` and keeps the previous data on screen while it reloads. */
export function useApi<T>(path: string | null): Loaded<T> {
  const { locale } = useSession();
  const router = useRouter();
  const [version, setVersion] = useState(0);
  const [state, setState] = useState<{ path: string | null; data: T | null; error: ApiError | null }>(
    { path: null, data: null, error: null },
  );
  const latest = useRef(router);
  useEffect(() => {
    latest.current = router;
  });
  useEffect(() => {
    if (path === null) return;
    const abort = new AbortController();
    api<T>(path, { signal: abort.signal }).then(
      (data) => setState({ path, data, error: null }),
      (e: unknown) => {
        if (abort.signal.aborted || !(e instanceof ApiError)) return;
        if (e.status === 401) latest.current.replace(`/${locale}/login`);
        else setState({ path, data: null, error: e });
      },
    );
    return () => abort.abort();
  }, [path, version, locale]);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const current = state.path === path;
  return { data: state.data, error: current ? state.error : null, loading: !current, reload };
}

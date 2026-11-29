// The one conversation between Cadre and the review page it frames. The page says hello
// (`review-surface:barHello`) as it loads; from then on Cadre hears that page only, from the origin
// it said hello from, and writes only to that origin. The bell in the page's bar (PageBell.ts),
// bug reports from the page (PageReport.ts) and where the visible screen ends (PageViewport.ts)
// each listen here rather than each doing the handshake. Review Surface's README, "Framing hosts",
// owns the messages. Messages only: another machine's page is cross-origin.

import { useEffect, useMemo, useRef, type RefObject } from 'react';

export type PageMessage = { type?: string; [key: string]: unknown };
/** Told of every message the framed page sends: its hello, and afterwards anything from its origin. */
export type PageListener = (message: PageMessage, event: MessageEvent) => void;

export interface FramedPage {
  /** the origin the page said hello from, or null before it has (or after `forget`) */
  origin: () => string | null;
  /** write to the page, at the origin it said hello from; nothing before it has */
  send: (message: PageMessage) => void;
  /** hear the page; returns how to stop */
  listen: (fn: PageListener) => () => void;
  /** a page that loaded without saying hello: its old origin no longer counts */
  forget: () => void;
}

export function useFramedPage(frame: RefObject<HTMLIFrameElement | null>): FramedPage {
  const origin = useRef<string | null>(null);
  const listeners = useRef(new Set<PageListener>());
  useEffect(() => {
    const heard = (e: MessageEvent) => {
      const page = frame.current?.contentWindow;
      if (!page || e.source !== page) return;
      const m = (e.data || {}) as PageMessage;
      if (m.type === 'review-surface:barHello') {
        // a page with no origin of its own cannot be answered at a known address
        if (!e.origin || e.origin === 'null') return;
        origin.current = e.origin;
      } else if (origin.current === null || e.origin !== origin.current) {
        return;
      }
      for (const fn of [...listeners.current]) fn(m, e);
    };
    window.addEventListener('message', heard);
    return () => window.removeEventListener('message', heard);
  }, [frame]);
  return useMemo<FramedPage>(() => ({
    origin: () => origin.current,
    send: (message) => {
      const page = frame.current?.contentWindow;
      if (page && origin.current !== null) page.postMessage(message, origin.current);
    },
    listen: (fn) => {
      listeners.current.add(fn);
      return () => { listeners.current.delete(fn); };
    },
    forget: () => { origin.current = null; },
  }), [frame]);
}

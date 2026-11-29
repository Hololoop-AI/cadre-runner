// Bug reports from a framed review page. When the page offers its bar (`review-surface:barHello`,
// the same handshake the bell uses), Cadre offers it a report mode
// (`review-surface-host:carryReport`): the page then shows a bug button, and in that mode a
// click on an element opens a report box beside it. A report arrives as `review-surface:report`
// with the element it points at and the page's file. A review page runs sandboxed in an origin of
// its own, so Cadre cannot draw it: no picture is offered unless the page can be reached (it
// cannot today); the page file, the element and the window size let whoever fixes it open the
// same page at the same size. Cadre files it like the fleet's own bug button
// (POST /bugs) and answers `review-surface-host:reportDone`. Review Surface's README, "Framing
// hosts", owns the messages.

import { useEffect, useRef, type RefObject } from 'react';
import { BUG_COLOR, CHOICES, PICTURE_MOST, landedCard } from './bugReport';
import type { FramedPage, PageMessage } from './framedPage';
import { captureView } from './capture';
import { MOUNT } from './router';
import { useServer } from './server';

/** The page's report box: what a picture of the page must leave out. */
const leaveOutReportBox = (el: Element) => el.classList?.contains('review-surface-annotation-root');

/** The artifact the review page shows, when this window may draw it (same machine), else null. */
export function framedArtifact(frame: HTMLIFrameElement | null): Document | null {
  try {
    const chrome = frame?.contentDocument;
    const inner = chrome?.querySelector<HTMLIFrameElement>('iframe');
    return inner?.contentDocument ?? null;
  } catch {
    return null; // another machine's page: it cannot be drawn from here
  }
}

/** The element a report points at, in words for the card: its tag, its text, the heading it sits under. */
export function elementWords(el: { tag?: string; text?: string; heading?: string; selector?: string } | undefined): string {
  if (!el) return '';
  // the element's own quotation marks are dropped: the words are quoted here
  const text = String(el.text || '').trim().replace(/\s+/g, ' ').replace(/^[“"']+|[”"']+$/g, '').slice(0, 120);
  return [el.tag && `<${el.tag}>`, text && `“${text}”`, el.heading && `under “${String(el.heading).slice(0, 80)}”`,
    el.selector && `(${String(el.selector).slice(0, 120)})`].filter(Boolean).join(' ');
}

/** How many filed reports are remembered, to recognise one sent again. */
const FILED_KEPT = 50;

export function usePageReport(page: FramedPage, frame: RefObject<HTMLIFrameElement | null>, cadre: string) {
  const server = useServer();
  // the page's cadre arrives after the page has said hello, and must not reset the conversation
  const cadreRef = useRef(cadre);
  cadreRef.current = cadre;
  // reports already filed (or being filed), by the page's id: a resend after "no answer came
  // back" carries the same id, and gets the first one's answer rather than a second card
  const filed = useRef(new Map<string, Promise<Record<string, unknown>>>());
  useEffect(() => page.listen((m) => {
    const iframe = frame.current;
    if (!iframe) return;
    if (m.type === 'review-surface:barHello') {
      page.send({
        type: 'review-surface-host:carryReport', label: 'Report a bug', color: BUG_COLOR,
        question: '', send: 'Send report', picture: framedArtifact(iframe) !== null,
        choices: CHOICES.map((c) => ({ id: c.action, label: c.label, says: c.says })),
      });
      return;
    }
    if (m.type !== 'review-surface:report') return;
    // only a choice Cadre offered: anything else is refused here, before it reaches the server
    if (!CHOICES.some((c) => c.action === m.choice)) {
      page.send({ type: 'review-surface-host:reportDone', id: m.id, ok: false, notice: 'Refused: choose what should happen to the report.' });
      return;
    }
    const id = String(m.id || '');
    const answer = (reply: Record<string, unknown>) => page.send({ type: 'review-surface-host:reportDone', id: m.id, ...reply });
    const before = id ? filed.current.get(id) : undefined;
    if (before) { void before.then(answer); return; }
    const outcome = fileReport(m, iframe);
    if (id) filed.current.set(id, outcome);
    void outcome.then((reply) => {
      // a refused report may be tried again as itself. One whose answer was lost may have been
      // filed, so it keeps its id: sent again it gets the same answer rather than a second card
      if (reply.refused && id) filed.current.delete(id);
      // the newest reports are enough to recognise a resend: the oldest go
      while (filed.current.size > FILED_KEPT) filed.current.delete(filed.current.keys().next().value as string);
      const { refused: _refused, ...told } = reply;
      answer(told);
    });
  }), [page, frame]);

  async function fileReport(m: PageMessage, iframe: HTMLIFrameElement): Promise<Record<string, unknown>> {
    const pageInfo = (m.page || {}) as { key?: unknown };
    const form = new URLSearchParams({
      text: String(m.text || ''), action: String(m.choice || ''),
      cadre: cadreRef.current, tab: 'review page', screen: window.location.pathname + window.location.search,
      width: String(window.innerWidth), height: String(window.innerHeight),
      element: elementWords(m.element as Parameters<typeof elementWords>[0]),
      // the page's session: the server looks up its file, and keeps a copy of the page as it is
      page_key: String(pageInfo.key || ''),
    });
    if (m.picture) {
      const doc = framedArtifact(iframe);
      if (doc) {
        try { form.set('picture', await captureView(doc, leaveOutReportBox, PICTURE_MOST)); } catch (err) { console.warn('bug report: no picture of the page', err); }
      }
    }
    try {
      const landed = await server.post('/bugs', form);
      if (landed.refused) return { ok: false, notice: landed.notice, refused: true };
      const card = landedCard({ ...landed, path: landed.path || landed.location.split('?')[0] });
      return { ok: true, notice: card.said, href: window.location.origin + MOUNT + card.href, linkLabel: 'View card' };
    } catch (err) {
      return { ok: false, notice: err instanceof Error ? err.message : String(err) };
    }
  }
}

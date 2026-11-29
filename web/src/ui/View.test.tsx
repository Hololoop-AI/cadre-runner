import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ServerProvider } from './server';
import { ViewScreen } from './View';
import { NotificationCenter } from './Bell';

// The frame is a screen of the app: it loads the chosen machine's page, so it
// works whichever machine is chosen. Its bar is the way up and the title
// only: study starts from a thread on the page, so the bar has no study box
// and no "open alone" link.
function answering(view: object) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(view), { headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('ViewScreen', () => {
  it("frames this machine's page under a way back and its title, with no study box", async () => {
    answering({ key: 'k1', session: '/session/k1', title: 'Pantry plan', task: 'task-a' });
    await act(async () => { render(<ServerProvider base=""><ViewScreen pageKey="k1" /></ServerProvider>); });
    expect(screen.getByLabelText('Pantry plan').getAttribute('src')).toBe(window.location.origin + '/session/k1');
    // no title on the frame: the app would show it as a tooltip over the page
    expect(document.querySelector('iframe')?.hasAttribute('title')).toBe(false);
    expect(screen.getByText('Pantry plan')).toBeTruthy();
    expect(document.title).toBe('Pantry plan — Cadre');
    expect(screen.getByText('← back').getAttribute('href')).toBe(window.location.origin + '/');
    expect(screen.queryByPlaceholderText(/study a topic/)).toBeNull();
    expect(screen.queryByText(/open alone/)).toBeNull();
  });

  it('goes up to the home of the cadre the page belongs to, named on the link', async () => {
    answering({ key: 'k3', session: '/session/k3', title: 'Curry', task: 'task-c', cadre: 'kitchen', cadre_name: 'Kitchen' });
    await act(async () => { render(<ServerProvider base=""><ViewScreen pageKey="k3" /></ServerProvider>); });
    expect(screen.getByText('← back').getAttribute('href')).toBe(window.location.origin + '/c/kitchen');
    expect(screen.getByText('← back').getAttribute('title')).toBe("back to Kitchen's home");
  });

  it("frames the chosen machine's page", async () => {
    const calls = answering({ key: 'k2', session: '/session/k2', title: '', task: null });
    await act(async () => { render(<ServerProvider base="http://box-2:8183"><ViewScreen pageKey="k2" /></ServerProvider>); });
    expect(calls[0].url).toBe('http://box-2:8183/api/view/k2');
    expect(screen.getByLabelText('Review page').getAttribute('src')).toBe('http://box-2:8183/session/k2');
    expect(screen.queryByText(/open alone/)).toBeNull();
    expect(document.title).toBe('Surface — Cadre');
  });

  // The bell lives in the page's own bar, where it used to be; the frame's bar
  // keeps the way back and the title, slim. The page offers the slot, the frame
  // answers and says what the bell shows, and a click on the page's bell opens
  // Cadre's own menu under it.
  // The messages are Review Surface's (README, "Framing hosts"); its
  // test/chrome-client-queue.test.js pins the same literals from the page's side.
  describe("the bell in the page's bar", () => {
    async function framed(notifications: object[] = []) {
      // the bell's chime lock and stream, as Bell.test.tsx stands them in
      Object.defineProperty(navigator, 'locks', { configurable: true, value: { request: async (_: string, fn: () => unknown) => fn() } });
      vi.stubGlobal('EventSource', class { addEventListener() {} close() {} });
      vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(JSON.stringify(
        url.includes('/api/notifications') ? { notifications }
          : { key: 'k1', session: '/session/k1', title: 'Pantry plan', task: null }),
        { headers: { 'Content-Type': 'application/json' } })));
      await act(async () => { render(<ServerProvider base=""><NotificationCenter exclude="k1"><ViewScreen pageKey="k1" /></NotificationCenter></ServerProvider>); });
      const iframe = screen.getByLabelText('Pantry plan') as HTMLIFrameElement;
      const page = iframe.contentWindow!;
      const posted: { type: string; [k: string]: unknown }[] = [];
      vi.spyOn(page, 'postMessage').mockImplementation((m: unknown) => { posted.push(m as { type: string }); });
      const say = (data: object, source: Window | null = page) =>
        act(() => { window.dispatchEvent(new MessageEvent('message', { data, source, origin: window.location.origin })); });
      return { iframe, posted, say };
    }
    const frameBell = () => document.querySelector('.viewbar .fbell-button') as HTMLButtonElement | null;

    it('the frame draws no bell of its own while the page carries it, and tells the page what it shows', async () => {
      localStorage.setItem('review-surface:notifications-seen-at', '2026-01-01T00:00:00.000Z');
      const { posted, say } = await framed([
        { key: 'k2', url: '/session/k2', title: 'Other', at: '2026-11-17T10:05:00.000Z', label: 'Run timed out', actionable: true, problem: true },
        { key: 'k3', url: '/session/k3', title: 'Older', at: '2026-01-01T00:00:00.000Z', label: 'Your turn', actionable: true }]);
      expect(frameBell()?.hidden).toBe(true);
      await say({ type: 'review-surface:barHello' });
      expect(posted[0]).toEqual({ type: 'review-surface-host:carryBell' });
      const state = posted.filter((m) => m.type === 'review-surface-host:bellState').at(-1);
      expect(state).toMatchObject({ count: 1, problem: true, open: false, label: 'Notifications, 1 new, 1 failed' });
      expect(frameBell()?.hidden).toBe(true);
    });

    it("a click on the page's bell opens Cadre's menu under it; Escape in the page closes it", async () => {
      const { iframe, posted, say } = await framed();
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1400 });
      iframe.getBoundingClientRect = () => ({ top: 35, left: 0, right: 1400, bottom: 800, width: 1400, height: 765, x: 0, y: 35, toJSON() {} });
      await say({ type: 'review-surface:barHello' });
      await say({ type: 'review-surface:bellClick', rect: { top: 11, right: 1288, bottom: 45, left: 1254 } });
      const menu = screen.getByRole('menu', { name: 'Notifications' });
      expect(menu.style.position).toBe('fixed');
      expect(menu.style.top).toBe(35 + 45 + 6 + 'px');
      expect(menu.style.right).toBe(1400 - 1288 + 'px');
      expect(posted.filter((m) => m.type === 'review-surface-host:bellState').at(-1)).toMatchObject({ open: true });
      await say({ type: 'review-surface:bellClose' });
      expect(screen.queryByRole('menu', { name: 'Notifications' })).toBeNull();
    });

    it("the closing click lands on Cadre's shield, as before", async () => {
      const { say } = await framed();
      await say({ type: 'review-surface:barHello' });
      await say({ type: 'review-surface:bellClick', rect: { top: 11, right: 1288, bottom: 45, left: 1254 } });
      fireEvent.mouseDown(document.querySelector('.fbell-shield')!);
      expect(screen.queryByRole('menu', { name: 'Notifications' })).toBeNull();
    });

    it('a page that loads without offering gets the bell back in the frame bar', async () => {
      const { iframe, say } = await framed();
      await act(async () => { fireEvent.load(iframe); });
      expect(frameBell()?.hidden).toBe(false);
      // a page that offers on its next load takes it back
      await say({ type: 'review-surface:barHello' });
      await act(async () => { fireEvent.load(iframe); });
      expect(frameBell()?.hidden).toBe(true);
    });

    it('messages from any other window, and clicks before the page offered, are ignored', async () => {
      const { posted, say } = await framed();
      await say({ type: 'review-surface:barHello' }, window);
      expect(posted).toEqual([]);
      await say({ type: 'review-surface:bellClick', rect: { top: 1, right: 2, bottom: 3, left: 0 } });
      expect(screen.queryByRole('menu', { name: 'Notifications' })).toBeNull();
    });

    it('a page cannot hang the menu off the window, and a resize closes it', async () => {
      const { iframe, say } = await framed();
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1400 });
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: 800 });
      iframe.getBoundingClientRect = () => ({ top: 35, left: 0, right: 1400, bottom: 800, width: 1400, height: 765, x: 0, y: 35, toJSON() {} });
      await say({ type: 'review-surface:barHello' });
      await say({ type: 'review-surface:bellClick', rect: { top: 0, right: 99999, bottom: -500, left: 0 } });
      const menu = screen.getByRole('menu', { name: 'Notifications' });
      expect(menu.style.right).toBe('12px');
      expect(menu.style.top).toBe('12px');
      await act(async () => { window.dispatchEvent(new Event('resize')); });
      expect(screen.queryByRole('menu', { name: 'Notifications' })).toBeNull();
    });

    it('a page that says hello is told where the screen that shows ends, and again when that changes', async () => {
      const vv = new EventTarget() as EventTarget & { offsetTop: number; height: number };
      Object.assign(vv, { offsetTop: 0, height: 700 });
      Object.defineProperty(window, 'visualViewport', { configurable: true, value: vv });
      const { posted, say } = await framed();
      try {
        await say({ type: 'review-surface:barHello' });
        expect(posted.filter((m) => m.type === 'review-surface-host:viewport').at(-1)).toMatchObject({ top: 0, bottom: 700 });
        vv.height = 380; // an iPhone keyboard opens
        await act(async () => { vv.dispatchEvent(new Event('resize')); });
        expect(posted.filter((m) => m.type === 'review-surface-host:viewport').at(-1)).toMatchObject({ top: 0, bottom: 380 });
        // the page pans up for a focused field, and no event says so: the next look catches it
        Object.assign(vv, { offsetTop: 120 });
        await act(async () => { await new Promise((r) => setTimeout(r, 350)); });
        expect(posted.filter((m) => m.type === 'review-surface-host:viewport').at(-1)).toMatchObject({ top: 120, bottom: 500 });
      } finally {
        Object.defineProperty(window, 'visualViewport', { configurable: true, value: undefined });
      }
    });

    it('a page that reloads and offers again is told what the bell shows', async () => {
      const { iframe, posted, say } = await framed();
      await say({ type: 'review-surface:barHello' });
      await act(async () => { fireEvent.load(iframe); });
      posted.length = 0;
      await say({ type: 'review-surface:barHello' });
      expect(posted.map((m) => m.type).filter((t) => t.includes('Bell') || t.includes('bell')))
        .toEqual(['review-surface-host:carryBell', 'review-surface-host:bellState']);
    });
  });

  describe('bug reports from the page', () => {
    async function framedForReports({ viewLate = false, answerLost = false } = {}) {
      const sent: { url: string; body: URLSearchParams }[] = [];
      // viewLate: the page's own facts (its cadre) arrive only after the page has said hello
      let releaseView = () => {};
      const viewArrives = viewLate ? new Promise<void>((r) => { releaseView = r; }) : Promise.resolve();
      Object.defineProperty(navigator, 'locks', { configurable: true, value: { request: async (_: string, fn: () => unknown) => fn() } });
      vi.stubGlobal('EventSource', class { addEventListener() {} close() {} });
      vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === 'POST') {
          sent.push({ url, body: new URLSearchParams(String(init.body)) });
          // answerLost: the card is filed, but the answer never makes it back
          if (answerLost) throw new TypeError('Failed to fetch');
          return new Response(JSON.stringify({ notice: 'A new session was started for this report: “Total is wrong”. You will be notified when the agent is back with a review page.',
            location: '/c/dev/kanban?notice=x', card: 'abc123', column: 'doing' }), { headers: { 'Content-Type': 'application/json' } });
        }
        if (!url.includes('/api/notifications')) await viewArrives;
        return new Response(JSON.stringify(url.includes('/api/notifications') ? { notifications: [] }
          : { key: 'k1', session: '/session/k1', title: 'Pantry plan', task: null, cadre: 'kitchen' }),
        { headers: { 'Content-Type': 'application/json' } });
      }));
      await act(async () => { render(<ServerProvider base=""><NotificationCenter exclude="k1"><ViewScreen pageKey="k1" /></NotificationCenter></ServerProvider>); });
      const iframe = (screen.queryByLabelText('Pantry plan') || screen.getByLabelText('Review page')) as HTMLIFrameElement;
      const page = iframe.contentWindow!;
      const posted: { type: string; [k: string]: unknown }[] = [];
      vi.spyOn(page, 'postMessage').mockImplementation((m: unknown) => { posted.push(m as { type: string }); });
      const say = (data: object) => act(async () => {
        window.dispatchEvent(new MessageEvent('message', { data, source: page, origin: window.location.origin }));
      });
      const viewLoads = () => act(async () => { releaseView(); await viewArrives; });
      return { posted, say, sent, viewLoads };
    }

    it('offers the page a report mode with the two outcomes, neither chosen', async () => {
      const { posted, say } = await framedForReports();
      await say({ type: 'review-surface:barHello' });
      const offer = posted.find((m) => m.type === 'review-surface-host:carryReport');
      expect(offer).toMatchObject({ label: 'Report a bug', color: '#d28a37', question: '', send: 'Send report' });
      expect((offer?.choices as { id: string }[]).map((c) => c.id)).toEqual(['fix', 'backlog']);
    });

    it('files a report with the element it points at, and tells the page where the card is', async () => {
      const { posted, say, sent } = await framedForReports();
      await say({ type: 'review-surface:barHello' });
      await say({ type: 'review-surface:report', id: 'r1', choice: 'fix', text: 'Total is wrong', picture: false,
        element: { tag: 'td', text: '“42”', heading: 'Costs', selector: 'table > tr:nth-child(2) > td' },
        page: { key: 'k1', file: '/pages/pantry.html', title: 'Pantry plan' } });
      await vi.waitFor(() => expect(posted.some((m) => m.type === 'review-surface-host:reportDone')).toBe(true));
      const body = Object.fromEntries(sent[0].body);
      expect(sent[0].url).toContain('/bugs');
      expect(body).toMatchObject({ text: 'Total is wrong', action: 'fix', cadre: 'kitchen', tab: 'review page' });
      expect(body.element).toBe('<td> “42” under “Costs” (table > tr:nth-child(2) > td)');
      expect(body.picture).toBeUndefined();
      expect(body.page_key).toBe('k1'); // the server looks up the file itself
      expect(posted.find((m) => m.type === 'review-surface-host:reportDone')).toMatchObject({
        id: 'r1', ok: true, notice: 'A new session was started for this report. You will be notified when the agent is back with a review page.',
        href: window.location.origin + '/c/dev/kanban?card=abc123', linkLabel: 'View card' });
    });

    it('still answers a page that said hello before its cadre was known', async () => {
      const { posted, say, sent, viewLoads } = await framedForReports({ viewLate: true });
      await say({ type: 'review-surface:barHello' });
      await viewLoads(); // the page's cadre arrives, and the screen draws again
      await say({ type: 'review-surface:report', id: 'r2', choice: 'backlog', text: 'Late cadre', picture: false });
      await vi.waitFor(() => expect(posted.some((m) => m.type === 'review-surface-host:reportDone')).toBe(true));
      expect(Object.fromEntries(sent[0].body)).toMatchObject({ text: 'Late cadre', cadre: 'kitchen' });
    });

    it('a resent report with the same id files once, and the resend gets the first answer', async () => {
      const { posted, say, sent } = await framedForReports();
      await say({ type: 'review-surface:barHello' });
      await say({ type: 'review-surface:report', id: 'r7', choice: 'backlog', text: 'Total is wrong', picture: false });
      await say({ type: 'review-surface:report', id: 'r7', choice: 'backlog', text: 'Total is wrong', picture: false });
      await vi.waitFor(() => expect(posted.filter((m) => m.type === 'review-surface-host:reportDone').length).toBe(2));
      expect(sent.length).toBe(1);
      const [a, b] = posted.filter((m) => m.type === 'review-surface-host:reportDone');
      expect(b).toEqual(a);
    });

    it('a report whose answer was lost keeps its id: sent again it makes no second card', async () => {
      const { posted, say, sent } = await framedForReports({ answerLost: true });
      await say({ type: 'review-surface:barHello' });
      await say({ type: 'review-surface:report', id: 'r8', choice: 'fix', text: 'Total is wrong', picture: false });
      await vi.waitFor(() => expect(posted.filter((m) => m.type === 'review-surface-host:reportDone').length).toBe(1));
      await say({ type: 'review-surface:report', id: 'r8', choice: 'fix', text: 'Total is wrong', picture: false });
      await vi.waitFor(() => expect(posted.filter((m) => m.type === 'review-surface-host:reportDone').length).toBe(2));
      expect(sent.length).toBe(1);
      expect(posted.find((m) => m.type === 'review-surface-host:reportDone')).toMatchObject({ id: 'r8', ok: false });
    });

    it('refuses a choice Cadre did not offer, without filing anything', async () => {
      const { posted, say, sent } = await framedForReports();
      await say({ type: 'review-surface:barHello' });
      await say({ type: 'review-surface:report', id: 'r9', choice: 'deploy', text: 'x', picture: false });
      expect(sent).toEqual([]);
      expect(posted.find((m) => m.type === 'review-surface-host:reportDone')).toMatchObject({ id: 'r9', ok: false });
    });

    it('takes no report from a page that never offered its bar', async () => {
      const { posted, say, sent } = await framedForReports();
      await say({ type: 'review-surface:report', id: 'r1', choice: 'fix', text: 'x' });
      expect(sent).toEqual([]);
      expect(posted.some((m) => m.type === 'review-surface-host:reportDone')).toBe(false);
    });
  });
});

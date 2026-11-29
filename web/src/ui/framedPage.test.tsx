import { act, cleanup, render } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useFramedPage, type FramedPage, type PageMessage } from './framedPage';

// The one conversation with a framed review page: its hello first, then only that page, from the
// origin it said hello from.
afterEach(cleanup);

function setup() {
  let page!: FramedPage;
  const heard: PageMessage[] = [];
  function Host() {
    const frame = useRef<HTMLIFrameElement>(null);
    page = useFramedPage(frame);
    return <iframe ref={frame} title="page" />;
  }
  const view = render(<Host />);
  const win = (view.container.querySelector('iframe') as HTMLIFrameElement).contentWindow!;
  const posted: [unknown, string][] = [];
  vi.spyOn(win, 'postMessage').mockImplementation(((m: unknown, o: string) => { posted.push([m, o]); }) as typeof win.postMessage);
  page.listen((m) => heard.push(m));
  const say = (data: object, origin = 'https://page.example', source: Window | null = win) =>
    act(() => { window.dispatchEvent(new MessageEvent('message', { data, origin, source })); });
  return { page: () => page, heard, posted, say };
}

describe('useFramedPage', () => {
  it('hears nothing before the hello, then only that page from its origin, and writes only there', () => {
    const { page, heard, posted, say } = setup();
    say({ type: 'review-surface:report' });
    page().send({ type: 'x' });
    expect(heard).toEqual([]);
    expect(posted).toEqual([]);
    say({ type: 'review-surface:barHello' });
    say({ type: 'review-surface:bellClick' });
    say({ type: 'review-surface:report' }, 'https://elsewhere.example');
    say({ type: 'review-surface:report' }, 'https://page.example', window);
    expect(heard.map((m) => m.type)).toEqual(['review-surface:barHello', 'review-surface:bellClick']);
    page().send({ type: 'review-surface-host:carryBell' });
    expect(posted).toEqual([[{ type: 'review-surface-host:carryBell' }, 'https://page.example']]);
  });

  it('refuses a hello from a page with no origin of its own, and forgets a page that loaded without one', () => {
    const { page, heard, say } = setup();
    say({ type: 'review-surface:barHello' }, 'null');
    expect(page().origin()).toBeNull();
    say({ type: 'review-surface:barHello' });
    expect(page().origin()).toBe('https://page.example');
    page().forget();
    say({ type: 'review-surface:bellClick' });
    expect(heard.map((m) => m.type)).toEqual(['review-surface:barHello']);
  });
});

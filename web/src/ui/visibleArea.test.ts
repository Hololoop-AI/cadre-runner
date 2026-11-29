import { describe, expect, it } from 'vitest';
import { noFocusZoomOnIos, trackVisibleArea, visibleBottomIn, visibleTopIn } from './visibleArea';

function fakeWindow(ua: string, platform = 'Linux', touch = 0) {
  const meta = document.createElement('meta');
  meta.name = 'viewport';
  meta.content = 'width=device-width, initial-scale=1';
  const doc = document.implementation.createHTMLDocument('x');
  doc.head.appendChild(meta);
  const vv = Object.assign(new EventTarget(), { offsetTop: 0, height: 700 });
  const win = Object.assign(new EventTarget(), {
    document: doc, navigator: { userAgent: ua, platform, maxTouchPoints: touch }, visualViewport: vv, innerHeight: 800,
  }) as unknown as Window;
  return { win, meta, vv, doc };
}

describe('visible area', () => {
  it('keeps --vv-top and --vv-height on <html> following the visible screen', () => {
    const { win, vv, doc } = fakeWindow('x');
    trackVisibleArea(win);
    expect(doc.documentElement.style.getPropertyValue('--vv-height')).toBe('700px');
    Object.assign(vv, { height: 380, offsetTop: 40 });
    vv.dispatchEvent(new Event('resize'));
    expect(doc.documentElement.style.getPropertyValue('--vv-height')).toBe('380px');
    expect(doc.documentElement.style.getPropertyValue('--vv-top')).toBe('40px');
    expect(visibleBottomIn(91, win)).toBe(329);
    expect(visibleTopIn(91, win)).toBe(0); // the frame starts below what scrolled away
    Object.assign(vv, { offsetTop: 150 });
    expect(visibleTopIn(91, win)).toBe(59);
  });

  it('stops focus zoom on iPhones and iPads only', () => {
    const iphone = fakeWindow('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)');
    noFocusZoomOnIos(iphone.win);
    expect(iphone.meta.content).toBe('width=device-width, initial-scale=1, maximum-scale=1');
    const ipad = fakeWindow('Mozilla/5.0 (Macintosh)', 'MacIntel', 5);
    noFocusZoomOnIos(ipad.win);
    expect(ipad.meta.content).toContain('maximum-scale=1');
    const android = fakeWindow('Mozilla/5.0 (Linux; Android 14; Pixel 7)');
    noFocusZoomOnIos(android.win);
    expect(android.meta.content).toBe('width=device-width, initial-scale=1'); // pinch zoom stays on Android
  });
});

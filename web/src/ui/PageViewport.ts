// Where the screen that shows ends, told to the framed review page. On an iPhone the keyboard
// shrinks only this window's visual viewport: the page, two frames down, would never learn the
// keyboard is open, and its note box, chat and menus would sit under it. So once the page has
// said hello (`review-surface:barHello`, the bell's handshake), Cadre sends
// `review-surface-host:viewport` with the lowest visible y in the page's own coordinates, and again
// whenever that changes. Review Surface's README, "Framing hosts", owns the message. It carries
// the top as well (an iPhone pans the page up for a focused field), and is looked at again a few
// times a second while the page is open: iOS can report the keyboard late, or not at all.

import { useEffect, type RefObject } from 'react';
import type { FramedPage } from './framedPage';
import { visibleBottomIn, visibleTopIn } from './visibleArea';

export function usePageViewport(page: FramedPage, frame: RefObject<HTMLIFrameElement | null>) {
  useEffect(() => {
    let last = '';
    const tell = () => {
      const iframe = frame.current;
      if (!iframe || page.origin() === null || document.hidden) return;
      const frameTop = iframe.getBoundingClientRect().top;
      const bottom = visibleBottomIn(frameTop), top = visibleTopIn(frameTop);
      if (!(bottom > top) || `${top},${bottom}` === last) return;
      last = `${top},${bottom}`;
      page.send({ type: 'review-surface-host:viewport', top, bottom });
    };
    // only a change is sent, so looking often costs nothing when nothing moves
    const poll = window.setInterval(tell, 300);
    const stop = page.listen((m) => {
      if (m.type !== 'review-surface:barHello') return;
      last = ''; // a reloaded page is told again
      tell();
    });
    const vv = window.visualViewport;
    vv?.addEventListener('resize', tell);
    vv?.addEventListener('scroll', tell);
    window.addEventListener('resize', tell);
    return () => {
      window.clearInterval(poll);
      stop();
      vv?.removeEventListener('resize', tell);
      vv?.removeEventListener('scroll', tell);
      window.removeEventListener('resize', tell);
    };
  }, [page, frame]);
}

// The frame around one surface (/view/<key>): a bar with the way back to the
// page's cadre home and the page's title, and the agent's own page filling the
// rest of the window in an iframe. Study starts from a thread on the page itself (select a
// passage, then Study), so the bar carries no study box of its own.
//
// The page is the chosen machine's /session/<key>, so the frame works
// whichever machine the app is looking at, and from an app shell that is not
// served by any of them: the page server lets this machine's fleet and the
// configured machines' apps frame it (statusd.framable_header). The page's
// annotation layer is the page server's own script inside the frame; the
// frame never reaches into it beyond reading its title. The bell sits in the
// page's own bar, where it used to be, and the frame's bar stays slim
// (PageBell.ts); a page that cannot carry it gets it back up here.

import { useEffect, useRef, useState } from 'react';
import { noticeOf } from '../api';
import { cadreHref } from '../model';
import { MOUNT } from './router';
import { useOnce } from './Screen';
import { useServer } from './server';
import './view.css';
import { UpLink } from './Back';
import { Bell } from './Bell';
import { useFramedPage } from './framedPage';
import { usePageBell } from './PageBell';
import { usePageReport } from './PageReport';
import { usePageViewport } from './PageViewport';

const SESSION = '/session/';

export function ViewScreen({ pageKey }: { pageKey: string }) {
  const server = useServer();
  const { data } = useOnce(() => server.fetchView(pageKey), pageKey);
  // the surface shown now: a link inside the page can move the frame to another one
  const [key, setKey] = useState(pageKey);
  const [frameTitle, setFrameTitle] = useState('');
  const [notice] = useState(() => noticeOf(window.location.href));
  const frame = useRef<HTMLIFrameElement>(null);
  // the one conversation with the page: its hello, then the bell, bug reports and the visible screen
  const page = useFramedPage(frame);
  const pageBell = usePageBell(page, frame);
  // the page's own bug button: reports from it go where the fleet's go
  usePageReport(page, frame, data?.cadre || '');
  // where the screen ends, so the page keeps its boxes above an iPhone's keyboard
  usePageViewport(page, frame);
  const title = frameTitle || (key === pageKey ? data?.title : '') || '';

  useEffect(() => {
    document.title = (title || 'Surface') + ' — Cadre';
  }, [title]);

  // Same origin (this machine's page), the bar reads the page's title and
  // follows the frame to another surface. Another machine's page is
  // cross-origin: reading it throws, and the bar keeps what /api/view said.
  const onLoad = () => {
    pageBell.frameLoaded();
    try {
      const w = frame.current?.contentWindow;
      const d = w?.document;
      if (d?.title) setFrameTitle(d.title);
      const p = w?.location.pathname || '';
      if (p.startsWith(SESSION) && p.length > SESSION.length) {
        const next = p.slice(SESSION.length);
        setKey(next);
        // absolute: another machine's <base> would re-aim a relative URL
        // the same page keeps its deep link (query, #section); another page gets a clean address
        const same = window.location.pathname.endsWith('/view/' + next);
        history.replaceState(null, '', window.location.origin + MOUNT + '/view/' + next
          + (same ? window.location.search + window.location.hash : ''));
      }
    } catch {
      /* another machine's page: nothing to read */
    }
  };

  // a deep link's query and #section reach the page, as they would have at /session/<key>
  const deep = new URLSearchParams(window.location.search);
  deep.delete('notice'); // the frame's own
  const src = server.url(SESSION + encodeURIComponent(pageKey) + (deep.size ? '?' + deep : '') + window.location.hash);
  // the way back: the page's cadre home when the fleet knows it, else the fleet
  const up = data?.cadre ? { href: cadreHref(data.cadre), name: data.cadre_name || '' } : { href: '/', name: '' };
  return (
    <div className="view">
      <nav className="viewbar">
        <span><UpLink href={window.location.origin + MOUNT + up.href} name={up.name} target="_self" /></span>
        <span className="title">{title}</span>
        {notice && <span className="notice">{notice}</span>}
        <Bell {...pageBell.bell} />
      </nav>
      {/* named for screen readers by aria-label, not title: the app shows every title as a
          tooltip (tooltips.ts), which put a stray "surface" tip over the page */}
      <iframe ref={frame} src={src} aria-label={title || 'Review page'} onLoad={onLoad} />
    </div>
  );
}

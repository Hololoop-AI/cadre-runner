// "Report a bug" from any fleet screen: a small button beside the bell opens a panel under it,
// the way the bell's own list opens, with one text field, what should happen, and one Send.
// Nothing is chosen for you: "Start fixing" starts an agent on it straight away; "Add to backlog"
// saves it and starts nothing (POST /bugs, runnerlib/bugs.py). Pressing the button first takes
// a picture of the screen as it is, without the panel; it goes with the report unless unticked.
// The report also carries the screen's address, the cadre and tab, and the window's size.
// Review pages send reports from their own annotation layer (View.tsx).

import { useEffect, useRef, useState } from 'react';
import { captureView } from './capture';
import { current, goInApp } from './router';
import { useServer } from './server';
import { BUG_COLOR, CHOICES, PICTURE_MOST, landedCard, type Action } from './bugReport';
import './bug.css';

// what the fleet's panel and review pages share, from where it lives
export { BUG_COLOR, CHOICES, PICTURE_MOST, landedCard };

// option A: a plain body with a centre line, drawn at the bell's line weight
const BUG_ICON = (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="6.5" y="6.5" width="11" height="15" rx="5.5" />
    <path d="M12 11v10.5M9 6.8l-1.5-3M15 6.8l1.5-3M6.5 12H3M6.5 16.5H3.5M17.5 12H21M17.5 16.5h3" />
  </svg>
);
const CLOSE_ICON = (
  <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true"><path d="M3.5 3.5l7 7M10.5 3.5l-7 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /></svg>
);

/** How long the confirmation stays before it closes itself, unless the pointer or focus is on it. */
export const DONE_MS = 8000;
/** The report panel: whatever a picture of the screen must leave out. */
export const leaveOutPanel = (el: Element) => el.classList?.contains('fbug-panel');

/** Where a report is sent from: the cadre and tab when it is a cadre's screen, the address, the window. */
export function reportWhere(): Record<string, string> {
  const r = current();
  return {
    cadre: r.screen === 'cadre' ? r.cadre : '',
    tab: r.screen === 'cadre' ? r.tab : r.screen,
    screen: window.location.pathname + window.location.search,
    width: String(window.innerWidth),
    height: String(window.innerHeight),
  };
}

export function BugReport() {
  const server = useServer();
  const wrap = useRef<HTMLSpanElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [action, setAction] = useState<Action | ''>('');
  const [sending, setSending] = useState(false);
  const [done, setDone] = useState<{ said: string; title: string; href: string } | null>(null);
  // the confirmation's own clock: it closes itself unless the pointer or focus is on it
  // whether the pointer is over the confirmation, or focus is in it: either pauses its clock
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const held = hovered || focused;
  // what is left of the confirmation's 8 s, and since when it has been running
  const clock = useRef({ left: DONE_MS, since: 0 });
  const [error, setError] = useState('');
  // the picture taken as the button was pressed: '' while it is being taken or when it failed
  const [picture, setPicture] = useState('');
  const [taking, setTaking] = useState(false);
  const [withPicture, setWithPicture] = useState(true);
  const shots = useRef(0);

  const close = () => { setOpen(false); setDone(null); setError(''); setHovered(false); setFocused(false); };
  useEffect(() => {
    if (!open) return;
    box.current?.focus({ preventScroll: true });
    const away = (e: MouseEvent) => { if (!wrap.current?.contains(e.target as Node)) close(); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') close(); };
    // the panel ends above a phone's keyboard: the part of the screen that shows, less where it starts
    const vv = window.visualViewport;
    const fit = () => {
      const panel = wrap.current?.querySelector<HTMLElement>('.fbug-panel');
      if (!panel) return;
      const shows = (vv?.height ?? window.innerHeight) + (vv?.offsetTop ?? 0);
      panel.style.setProperty('--fbug-room', `${Math.max(160, shows - panel.getBoundingClientRect().top - 12)}px`);
    };
    fit();
    vv?.addEventListener('resize', fit);
    window.addEventListener('resize', fit);
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', esc);
    return () => {
      vv?.removeEventListener('resize', fit);
      window.removeEventListener('resize', fit);
      document.removeEventListener('mousedown', away);
      document.removeEventListener('keydown', esc);
    };
  }, [open]);

  // a ticked picture still being taken holds Send back, so a report never goes without it unasked
  const ready = Boolean(text.trim() && action) && !(withPicture && taking);
  const send = async () => {
    if (!ready || sending) return;
    setSending(true); setError('');
    try {
      const form = new URLSearchParams({ text: text.trim(), action, ...reportWhere() });
      if (withPicture && picture) form.set('picture', picture);
      const landed = await server.post('/bugs', form);
      if (landed.refused) { setError(landed.notice); return; }
      setDone(landedCard({ ...landed, path: landed.path || landed.location.split('?')[0] }));
      setText(''); setAction(''); setPicture('');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  };
  const showCard = (href: string) => { close(); goInApp(href); };
  const cancel = () => { setText(''); setAction(''); close(); };
  // The confirmation closes itself after 8 s. Holding it (pointer over it, focus in it) pauses the
  // clock where it is; letting go carries on from there. It never starts over.
  useEffect(() => { clock.current = { left: DONE_MS, since: Date.now() }; }, [done]);
  useEffect(() => {
    if (!done || held) return;
    clock.current.since = Date.now();
    const t = window.setTimeout(close, clock.current.left);
    return () => {
      window.clearTimeout(t);
      clock.current.left = Math.max(0, clock.current.left - (Date.now() - clock.current.since));
    };
  }, [done, held]);
  const press = () => {
    if (open) { close(); return; }
    // the picture is of the screen as it was when the button was pressed, before the panel shows
    setTaking(true); setPicture('');
    // only the newest press's picture counts: a slow one from an earlier press is dropped
    const mine = ++shots.current;
    captureView(document, leaveOutPanel, PICTURE_MOST)
      .then((url) => { if (mine === shots.current) setPicture(url); },
        (e: unknown) => { console.warn('bug report: no picture of the screen', e); if (mine === shots.current) setPicture(''); })
      .finally(() => { if (mine === shots.current) setTaking(false); });
    setOpen(true);
  };

  const where = open ? reportWhere() : null;
  return (
    <span className="fbug" ref={wrap}>
      <button type="button" className="fbug-button" aria-label="Report a bug" aria-haspopup="dialog" aria-expanded={open}
        onClick={press}>{BUG_ICON}</button>
      {open && (
        <div className="fbug-panel" role="dialog" aria-labelledby="fbug-title">
          <div className="fbug-head">
            <span className="fbug-mark">{BUG_ICON}</span>
            <h3 id="fbug-title">Report a bug</h3>
            <button type="button" className="fbug-close" aria-label="Close" onClick={close}>{CLOSE_ICON}</button>
          </div>
          {done ? (
            <div className={held ? 'fbug-done held' : 'fbug-done'} role="status"
              onPointerEnter={() => setHovered(true)} onPointerLeave={() => setHovered(false)}
              onFocus={() => setFocused(true)}
              onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setFocused(false); }}>
              <p>{done.said}</p>
              {done.title && <p className="fbug-title">{`“${done.title}”`}</p>}
              <p className="fbug-foot">
                <button type="button" className="fbug-quiet" onClick={close}>Close</button>
                <a className="fbug-send fbug-view" href={done.href} onClick={(e) => { e.preventDefault(); showCard(done.href); }}>View card</a>
              </p>
              <span className="fbug-clock" aria-hidden="true" />
            </div>
          ) : (
            <>
              <textarea ref={box} rows={3} value={text} placeholder="What's wrong? What did you expect instead?"
                aria-label="What's wrong" onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void send(); } }} />
              {where && <p className="fbug-where">{[where.cadre && `from ${where.cadre}`, where.tab, `${where.width}×${where.height}`].filter(Boolean).join(' · ')}</p>}
              <fieldset className="fbug-choice" aria-label="What happens to it">
                <div className="fbug-pills">
                  {CHOICES.map((c) => (
                    <label key={c.action} className={action === c.action ? 'on' : ''}>
                      <input type="radio" name="fbug-action" value={c.action} checked={action === c.action}
                        onChange={() => setAction(c.action)} />{c.label}
                    </label>
                  ))}
                </div>
                <p className="fbug-says">{CHOICES.find((c) => c.action === action)?.says ?? ''}</p>
              </fieldset>
              <div className={withPicture ? 'fbug-picture' : 'fbug-picture off'}>
                <label><input type="checkbox" checked={withPicture} onChange={(e) => setWithPicture(e.target.checked)} />
                  <span>Include a picture of this screen</span></label>
                {picture ? <img src={picture} alt="The picture that goes with the report" />
                  : <span className="fbug-shot">{taking ? 'Taking it…' : 'No picture'}</span>}
              </div>
              {error && <p className="fbug-error" role="alert">{error}</p>}
              <p className="fbug-foot">
                <span className="fbug-hint">{ready ? '' : !text.trim() ? 'Say what is wrong' : !action ? 'Choose what happens to it' : 'Taking the picture…'}</span>
                <button type="button" className="fbug-quiet" onClick={cancel}>Cancel</button>
                <button type="button" className="fbug-send" disabled={!ready || sending} onClick={() => void send()}>
                  {sending ? 'Sending…' : 'Send report'}</button>
              </p>
            </>
          )}
        </div>
      )}
    </span>
  );
}

// The home page's header (statusd.render_home): spend, cards, every run, the
// live dot the page script drives, and + New work.

import type { ReactNode } from 'react';
import type { Live } from '../api';
import { usd } from '../model';
import { TopBar } from './TopBar';

/** New work's +, drawn rather than typed, so it sits in the middle of its button in every font. */
const PLUS = (
  <svg className="nwplus" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" focusable="false">
    <path d="M6 1v10M1 6h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
  </svg>
);

/*
 * Whether New work's words fit beside the title on a narrow screen, decided before anything is
 * drawn: an earlier version measured the bar after drawing it and the button flipped as the page
 * settled (rounds 63-70), and a rule by the name's letters was too blunt (round 71). The title's
 * text width is read once from its own font (the phone's own Georgia), and the screen widths it
 * fits from become width rules the browser applies at once (NEED_RULES). Nothing in the page is
 * measured, so nothing can change after the first paint.
 */
/** The title's font: fleet.css, body.home header h1. */
const TITLE_FONT = '600 20px Georgia, serif';
/** The rest of a phone's bar, in px: menu, + New work with its words, bug, bell, gaps and edges. */
const BAR_REST = 293;
/** Between 481 and 640 px the 7-day cost link shows as well (bell.css hides it below). */
const COST_LINK = 96;
/** Canvas text runs about 2% narrower than the drawn title; a little room on top. */
const slack = (w: number) => w * 1.03 + 4;
const STEP = 10;

let ctx: CanvasRenderingContext2D | null | undefined;
/** The title's width in px, from its font; by letters where there is no canvas (tests). */
export function titleWidth(title: string): number {
  if (ctx === undefined) {
    try { ctx = document.createElement('canvas').getContext('2d') ?? null; } catch { ctx = null; }
    if (ctx) ctx.font = TITLE_FONT;
  }
  return ctx ? ctx.measureText(title).width : [...title].length * 10;
}

/** Classes naming the narrowest screen New work's words fit on, beside `title`; `cost`: the
 * 7-day cost link is in the bar (between 481 and 640 px it shows beside them). */
export function newWorkFit(title: string, cost = true): string {
  const up = (px: number) => Math.ceil(px / STEP) * STEP;
  const phone = Math.min(490, Math.max(330, up(slack(titleWidth(title)) + BAR_REST)));
  const wide = Math.min(650, Math.max(490, up(slack(titleWidth(title)) + BAR_REST + (cost ? COST_LINK : 0))));
  return `nwfit-p${phone} nwfit-w${wide}`;
}

/** The width rules for every class newWorkFit can name: below its width, only the +. */
export function needRules(): string {
  const plusOnly = '#newworkbtn .nwlabel{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}#newworkbtn{width:34px;height:34px;padding:0}';
  const rules: string[] = [];
  for (let w = 330; w <= 490; w += STEP) {
    const sel = (inner: string) => inner.split('}').filter(Boolean).map((r) => `header.nwfit-p${w} ${r}}`).join('');
    rules.push(`@media (max-width:${Math.min(w, 481) - 1}px){${sel(plusOnly)}}`);
  }
  for (let w = 490; w <= 650; w += STEP) {
    const sel = (inner: string) => inner.split('}').filter(Boolean).map((r) => `header.nwfit-w${w} ${r}}`).join('');
    rules.push(`@media (min-width:481px) and (max-width:${Math.min(w, 641) - 1}px){${sel(plusOnly)}}`);
  }
  return rules.join('\n');
}

// in the page before the app first renders, so the first paint already follows them
if (typeof document !== 'undefined' && !document.getElementById('nwfit-rules')) {
  const style = document.createElement('style');
  style.id = 'nwfit-rules';
  style.textContent = needRules();
  document.head.appendChild(style);
}

const LIVE_TEXT: Record<Live, [string, string]> = {
  connecting: ['connecting…', ''],
  on: ['● live', 'Every machine is answering; updates within a couple of seconds'],
  half: ['● live', 'A machine is not answering, or cannot see its own review pages change; refreshes may lag'],
  off: ['○ reconnecting', 'Stream lost; refreshing every 30 s until it reconnects'],
};

/**
 * The header; `menu` (a phone's group button) and then `switcher` (the
 * machine select) sit after the title when there are any.
 */
export function Header({ weekUsd, live, snapshot, onNewWork, switcher, menu, groupName = '', boardHref = '/kanban', boardLabel = 'board', links = true }: {
  weekUsd: number | undefined; live: Live; snapshot: string | undefined; onNewWork: () => void;
  switcher?: ReactNode; menu?: ReactNode;
  /** the chosen group, after the dot: "Cadre.dev"; empty for Home */
  groupName?: string;
  /** where the board link goes: a cadre's own board tab, else /kanban */
  boardHref?: string;
  /** what that link says: board (the kanban board) or blackboard */
  boardLabel?: string;
  /** board, cards and every run; a cadre's home leaves them to its pages rail and Holo */
  links?: boolean;
}) {
  const [text, title] = LIVE_TEXT[live];
  return (
    <TopBar className={newWorkFit('Cadre' + (groupName ? '.' + groupName : ''), weekUsd != null)}>
      <h1>Cadre<span className="dot">.</span>{groupName && <span className="group">{groupName}</span>}</h1>{menu}{switcher}<span className="sp"></span>
      {weekUsd != null && <a href="/costs">{`${usd(weekUsd)} in 7 days`}</a>}
      {links && <><a href={boardHref}>{boardLabel}</a><a href="/cards">cards</a><a href="/runs">every run</a></>}
      <span id="live" className={live === 'connecting' ? 'live' : `live ${live}`}
        title={live === 'connecting' ? `snapshot ${snapshot || '—'}` : title}>{text}</span>
      <button type="button" className="primary" id="newworkbtn" onClick={onNewWork}>{PLUS}<span className="nwlabel">New work</span></button>
    </TopBar>
  );
}

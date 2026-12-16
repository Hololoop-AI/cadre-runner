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
export const TITLE_FONT = '600 20px Georgia, serif';
/** The rest of a phone's bar, in px: menu, + New work with its words, bug, bell, gaps and edges.
 * Measured in Chromium on 16 Dec 2026 with the words drawn as they are (Cadre.dev fits from
 * 384 px, Cadre.holo from 392 px), plus 2 px. Not counted: the machine switcher a phone's bar
 * carries with two or more machines; there the title's ellipsis (shell.css) is what gives way. */
const BAR_REST = 292;
/** At 360 px and below the bar's gaps are 6 px instead of 12 (bell.css): measured, Cadre.dev fits
 * from 354 px there (4 px more kept spare), which a rule for the wider gaps hid (driver, 16 Dec 2026). */
const NARROW_BAR_REST = 265;
/** Between 481 and 640 px the 7-day cost link shows as well (bell.css hides it below). */
const COST_LINK = 100;
/** Above 640 px the side rail takes the left of the screen, and a bar with the board, cards and
 * every run links (Cadre.holo) needs this much beside its title: measured, Cadre.holo fits from 682. */
const RAIL_LINKS_REST = 583;
/** Canvas text runs about 2% narrower than the drawn title; a little room on top. */
const slack = (w: number) => w * 1.03 + 4;
const STEP = 10;
/** Phone widths change by the pixel: the phone rules go in 4 px steps, not 10. */
const FINE = 4;

let ctx: CanvasRenderingContext2D | null | undefined;
/** The title's width in px, from its font; by letters where there is no canvas (tests). */
export function titleWidth(title: string): number {
  if (ctx === undefined) {
    try { ctx = document.createElement('canvas').getContext('2d') ?? null; } catch { ctx = null; }
    if (ctx) ctx.font = TITLE_FONT;
  }
  return ctx ? ctx.measureText(title).width : [...title].length * 10;
}

/** Classes naming the narrowest screen New work's words fit on, beside `title`, in each of the
 * bar's layouts: `n` at 360 px and below (narrower gaps), `p` up to 480, `w` up to 640 (`cost`: the
 * 7-day cost link shows there too), `r` beside the side rail above 640 (`links`: the board, cards
 * and every run links are in the bar; without them the words always fit there). */
export function newWorkFit(title: string, cost = true, links = false): string {
  return newWorkFitFor(titleWidth(title), cost, links);
}
/** newWorkFit, from the title's measured width in px (in TITLE_FONT). */
export function newWorkFitFor(width: number, cost = true, links = false): string {
  const up = (px: number, step: number) => Math.ceil(px / step) * step;
  const t = slack(width);
  const narrow = Math.min(364, Math.max(300, up(t + NARROW_BAR_REST, FINE)));
  const phone = Math.min(484, Math.max(360, up(t + BAR_REST, FINE)));
  const wide = Math.min(652, Math.max(480, up(t + BAR_REST + (cost ? COST_LINK : 0), FINE)));
  const base = `nwfit-n${narrow} nwfit-p${phone} nwfit-w${wide}`;
  // beside the rail a bar without those links always has room: no class, so no rule hides the words
  return links ? `${base} nwfit-r${Math.min(800, Math.max(660, up(t + RAIL_LINKS_REST, STEP)))}` : base;
}

/** The width rules for every class newWorkFit can name: below its width, only the +. */
export function needRules(): string {
  const plusOnly = '#newworkbtn .nwlabel{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}#newworkbtn{width:34px;height:34px;padding:0}';
  const rules: string[] = [];
  const add = (cls: string, media: string) =>
    rules.push(`@media ${media}{${plusOnly.split('}').filter(Boolean).map((r) => `header.${cls} ${r}}`).join('')}}`);
  for (let w = 300; w <= 364; w += FINE) add(`nwfit-n${w}`, `(max-width:${Math.min(w, 361) - 1}px)`);
  for (let w = 360; w <= 484; w += FINE) add(`nwfit-p${w}`, `(min-width:361px) and (max-width:${Math.min(w, 481) - 1}px)`);
  for (let w = 480; w <= 652; w += FINE) add(`nwfit-w${w}`, `(min-width:481px) and (max-width:${Math.min(w, 641) - 1}px)`);
  for (let w = 660; w <= 800; w += STEP) add(`nwfit-r${w}`, `(min-width:641px) and (max-width:${w - 1}px)`);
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
    <TopBar className={newWorkFit('Cadre' + (groupName ? '.' + groupName : ''), weekUsd != null, links)}>
      <h1>Cadre<span className="dot">.</span>{groupName && <span className="group">{groupName}</span>}</h1>{menu}{switcher}<span className="sp"></span>
      {weekUsd != null && <a href="/costs">{`${usd(weekUsd)} in 7 days`}</a>}
      {links && <><a href={boardHref}>{boardLabel}</a><a href="/cards">cards</a><a href="/runs">every run</a></>}
      <span id="live" className={live === 'connecting' ? 'live' : `live ${live}`}
        title={live === 'connecting' ? `snapshot ${snapshot || '—'}` : title}>{text}</span>
      <button type="button" className="primary" id="newworkbtn" onClick={onNewWork}>{PLUS}<span className="nwlabel">New work</span></button>
    </TopBar>
  );
}

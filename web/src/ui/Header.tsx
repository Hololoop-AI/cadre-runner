// The home page's header (statusd.render_home): spend, cards, every run, the
// live dot the page script drives, and + New work.

import type { ReactNode } from 'react';
import type { Live } from '../api';
import { usd } from '../model';
import { TopBar } from './TopBar';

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
    <TopBar>
      <h1>Cadre<span className="dot">.</span>{groupName && <span className="group">{groupName}</span>}</h1>{menu}{switcher}<span className="sp"></span>
      {weekUsd != null && <a href="/costs">{`${usd(weekUsd)} in 7 days`}</a>}
      {links && <><a href={boardHref}>{boardLabel}</a><a href="/cards">cards</a><a href="/runs">every run</a></>}
      <span id="live" className={live === 'connecting' ? 'live' : `live ${live}`}
        title={live === 'connecting' ? `snapshot ${snapshot || '—'}` : title}>{text}</span>
      <button type="button" className="primary" id="newworkbtn" onClick={onNewWork}>+<span className="nwlabel"> New work</span></button>
    </TopBar>
  );
}

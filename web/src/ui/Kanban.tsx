// /kanban: the Board — runnerlib/kanban.py's cards in their columns. The
// driver adds, drags, edits and removes cards here; agents do the same with
// `pipeline.py kanban`. Every change, from either side, moves this machine's
// fleet version, so the fleet stream (/fleet/events) says `change` and the
// board re-reads itself: pushed, not polled. React only: there is no Python
// page to match, so its look is its own (kanban.css).

import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import type { Live } from '../api';
import { buildHome, byColumn, runsOnCards, cardItemHref, cardRuns, cardTally, columnLabel, DRIVER, kanbanMove, OTHER, serverView, taskLabel, type Fleet, type Kanban, type KanbanCard } from '../model';
import { cadreHref, useChrome } from './Cadre';
import { CardBlock, tallyText } from './CardWork';
import './kanban.css';
import { Pending, Screen } from './Screen';
import { useServer } from './server';
import { BackLink } from './Back';

/** One change to the board, as POST /kanban takes it. */
export type BoardChange = Record<string, string> & { action: 'add' | 'move' | 'edit' | 'remove' };

const LIVE: Record<Live, string> = {
  connecting: 'connecting…',
  on: '● live',
  half: '● live (a machine is not answering; changes may lag)',
  off: '○ reconnecting; re-reading every 30 s until then',
};

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** What a card's item link says when its work has no title of its own. */
const itemLabel = (item: string) => (item.startsWith('page:') ? 'its page' : taskLabel(item));

/**
 * The Board screen: the chosen machine's board, kept current by its fleet
 * stream. Inside a cadre (`cadre`), a board that belongs to another cadre
 * is not shown: there is one board today, and it is Dev's. Given the fleet
 * (`fleet`, inside a cadre's app), any card opens above the columns to its
 * work, as a card on the cadre's home does: its runs as the graph that made
 * them, and Start work on this card.
 */
export function KanbanScreen({ cadre = '', fleet = null }: { cadre?: string; fleet?: Fleet | null }) {
  const server = useServer();
  const [board, setBoard] = useState<Kanban | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState(() => new URLSearchParams(window.location.search).get('notice') || '');
  const [live, setLive] = useState<Live>('connecting');
  // Only the newest read draws, and none while a change of ours is still on
  // its way: a read that left before it landed would undo a drag on screen.
  const reads = useRef(0);
  const sending = useRef(0);
  const refetch = useCallback(() => {
    const n = ++reads.current;
    const current = () => n === reads.current && sending.current === 0;
    server.fetchKanban()
      .then((b) => { if (current()) { setBoard(b); setError(''); } })
      .catch((e: unknown) => { if (current()) setError(message(e)); });
  }, [server]);
  useEffect(() => {
    refetch();
    return server.subscribe(refetch, setLive);
  }, [server, refetch]);

  const chrome = useChrome();
  // ?card=<id> opens that card, so a card can be linked to from anywhere; ?show=<id> only points
  // at it where it sits on the board (a bug report's card, just filed). Both follow the address
  // when it changes while the board is showing.
  const param = (name: string) => new URLSearchParams(window.location.search).get(name) || '';
  const [opened, setOpened] = useState(() => param('card'));
  const [shown, setShown] = useState(() => param('show'));
  useEffect(() => {
    const moved = () => { setOpened(param('card')); setShown(param('show')); };
    window.addEventListener('popstate', moved);
    return () => window.removeEventListener('popstate', moved);
  }, []);
  const [find, setFind] = useState('');
  const home = useMemo(() => (fleet ? buildHome(fleet, serverView(''), Date.now() / 1000, server.base || location.origin) : null), [fleet, server]);
  const pages = useMemo(() => home?.items.flatMap((it) => it.pages) ?? [], [home]);
  const open = board?.cards.find((c) => c.id === opened);
  const work = fleet && home ? {
    tally: (c: KanbanCard) => tallyText(cardTally(cardRuns(c, fleet))),
    onOpen: (c: KanbanCard) => setOpened((cur) => (cur === c.id ? '' : c.id)),
  } : undefined;

  const send = (change: BoardChange) => {
    // a drag lands at once; the server's answer, and the stream, confirm it
    if (change.action === 'move') setBoard((b) => b && kanbanMove(b, change.card, change.column, change.before || ''));
    sending.current += 1;
    server.post('/kanban', new URLSearchParams(change))
      .then(({ notice: said }) => setNotice(change.action === 'move' && !said.startsWith('Refused') ? '' : said))
      .catch((e: unknown) => setNotice(message(e)))
      .finally(() => {
        sending.current -= 1;
        refetch();
      });
  };

  return (
    <Screen name="Board" tab="Cadre — board">
      <p className="meta"><BackLink up={cadre ? cadreHref(cadre) : '/'} />{' · '}<span className={`live ${live}`}>{LIVE[live]}</span>
        {' · agents use '}<code>pipeline.py kanban</code></p>
      <p className="kfind">
        <input type="search" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find a card: title, note or id"
          aria-label="find a card" onKeyDown={(e) => { if (e.key === 'Escape') setFind(''); }} />
      </p>
      {notice && <p className="notice">{notice}</p>}
      {!board ? <Pending error={error} />
        : cadre && board.board !== cadre ? <p className="meta">{`This cadre has no kanban board. The one kanban board there is belongs to ${board.board}.`}</p>
          : <>
            {open && fleet && home && (
              <section className="kopen" aria-label={`The card ${open.title}, opened`}>
                <div className="card items">
                  <CardBlock key={open.id} card={open} fleet={fleet} home={home} pages={pages} onCards={runsOnCards(board)} open
                    cadre={cadre === OTHER ? 'other' : cadre} folder={chrome?.nav?.settings.folders[0] || ''}
                    onChanged={(said) => { setNotice(said); refetch(); }} />
                </div>
                <p className="kclose"><button type="button" className="ghost" onClick={() => setOpened('')}>Close the card</button></p>
              </section>
            )}
            <Board board={board} onChange={send} work={work} opened={opened} find={find} shown={shown} />
          </>}
    </Screen>
  );
}

/** The columns side by side (stacked on a phone), each with its add box and cards. */
/** What opening a card needs: its tally, and what opens it (absent off a cadre's app). */
export interface CardWorkHooks {
  tally: (c: KanbanCard) => string;
  onOpen: (c: KanbanCard) => void;
}

/** Whether a card matches what was typed in find: every word, in its title, note or id. */
export function cardMatches(card: KanbanCard, find: string): boolean {
  const hay = `${card.title}\n${card.note}\n${card.id}`.toLowerCase();
  return find.toLowerCase().split(/\s+/).filter(Boolean).every((w) => hay.includes(w));
}

export function Board({ board, onChange, work, opened = '', find = '', shown = '' }: {
  board: Kanban; onChange: (c: BoardChange) => void; work?: CardWorkHooks; opened?: string; find?: string;
  /** a card to point at where it sits: scrolled into view and marked for a moment */
  shown?: string;
}) {
  const shownCard = useRef<HTMLLIElement | null>(null);
  useEffect(() => { shownCard.current?.scrollIntoView?.({ block: 'center', behavior: 'smooth' }); }, [shown]);
  const [dragged, setDragged] = useState('');
  const [editing, setEditing] = useState('');
  const cols = byColumn(board);
  const drop = (e: DragEvent, column: string, before: string) => {
    e.preventDefault();
    e.stopPropagation();
    const card = dragged || e.dataTransfer.getData('text/plain');
    setDragged('');
    if (card) onChange({ action: 'move', card, column, before });
  };
  return (
    <div className="kanban">
      {board.columns.map((column, i) => {
        const all = cols.get(column) || [];
        const cards = all.filter((c) => cardMatches(c, find));
        return (
          <section key={column} className="kcol" data-column={column}
            onDragOver={(e) => e.preventDefault()} onDrop={(e) => drop(e, column, '')}>
            <h2>{columnLabel(column)} <span className="kn">{cards.length === all.length ? cards.length : `${cards.length} of ${all.length}`}</span></h2>
            <AddCard column={column} onChange={onChange} />
            <ol>
              {cards.map((c) => (
                <li key={c.id} className={['kcard', c.id === dragged && 'dragging', c.id === shown && 'kshown'].filter(Boolean).join(' ')}
                  ref={c.id === shown ? shownCard : undefined} draggable={editing !== c.id}
                  onDragStart={(e) => { e.dataTransfer.setData('text/plain', c.id); e.dataTransfer.effectAllowed = 'move'; setDragged(c.id); }}
                  onDragEnd={() => setDragged('')}
                  onDragOver={(e) => e.preventDefault()}
                  // the lower half of a card means "after it"
                  // the next card in the whole column, not the filtered one: find may hide it
                  onDrop={(e) => drop(e, column, lowerHalf(e) ? all[all.indexOf(c) + 1]?.id ?? '' : c.id)}>
                  {editing === c.id
                    ? <EditCard card={c} onChange={onChange} onDone={() => setEditing('')} />
                    : <CardFace card={c} prev={board.columns[i - 1]} next={board.columns[i + 1]}
                        onEdit={() => setEditing(c.id)} onChange={onChange} work={work} opened={opened === c.id} />}
                </li>
              ))}
            </ol>
          </section>
        );
      })}
    </div>
  );
}

function lowerHalf(e: DragEvent): boolean {
  const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
  return e.clientY > r.top + r.height / 2;
}

/** A card as it sits: its title opens the editor; ← and → move it a column (dragging is awkward on a phone). */
function CardFace({ card, prev, next, onEdit, onChange, work, opened }: {
  card: KanbanCard; prev?: string; next?: string; onEdit: () => void; onChange: (c: BoardChange) => void;
  work?: CardWorkHooks; opened: boolean;
}) {
  const move = (column: string) => onChange({ action: 'move', card: card.id, column, before: '' });
  return (
    <>
      <button type="button" className="ktitle" title="edit" onClick={onEdit}>{card.title}</button>
      {card.note && <p className="knote" title={card.note}>{card.note}</p>}
      {work && (
        <button type="button" className={opened ? 'kwork on' : 'kwork'} aria-expanded={opened}
          title="open this card above the board: its runs, and Start work on this card" onClick={() => work.onOpen(card)}>
          {`${opened ? '▾' : '▸'} ${work.tally(card) === 'no runs yet' ? 'start work' : work.tally(card)}`}
        </button>
      )}
      <div className="kfoot">
        {card.item && <a href={cardItemHref(card.item)}>{itemLabel(card.item)}</a>}
        {!work && card.runs.length > 0 && <span className="kruns">{`${card.runs.length} run${card.runs.length === 1 ? '' : 's'}`}</span>}
        {card.by !== DRIVER && <span className="kby" title={card.by}>{`by ${taskLabel(card.by)}`}</span>}
        <span className="sp"></span>
        <button type="button" className="ghost" disabled={!prev} aria-label={prev ? `Move to ${columnLabel(prev)}` : 'Move left'}
          onClick={() => prev && move(prev)}>←</button>
        <button type="button" className="ghost" disabled={!next} aria-label={next ? `Move to ${columnLabel(next)}` : 'Move right'}
          onClick={() => next && move(next)}>→</button>
      </div>
    </>
  );
}

/** A card opened: its title and note, saved together; or removed. */
function EditCard({ card, onChange, onDone }: { card: KanbanCard; onChange: (c: BoardChange) => void; onDone: () => void }) {
  return (
    <form className="kedit" onSubmit={(e) => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      onChange({ action: 'edit', card: card.id, title: String(f.get('title') || ''), note: String(f.get('note') || '') });
      onDone();
    }}>
      <input name="title" defaultValue={card.title} aria-label="title" maxLength={200} required autoFocus />
      <textarea name="note" defaultValue={card.note} aria-label="note" rows={3} placeholder="a note" />
      <div className="kfoot">
        <button type="submit" className="primary">Save</button>
        <button type="button" className="ghost" onClick={onDone}>Cancel</button>
        <span className="sp"></span>
        <button type="button" className="ghost" onClick={() => { onChange({ action: 'remove', card: card.id }); onDone(); }}>Remove</button>
      </div>
    </form>
  );
}

function AddCard({ column, onChange }: { column: string; onChange: (c: BoardChange) => void }) {
  return (
    <form className="kadd" onSubmit={(e) => {
      e.preventDefault();
      const input = e.currentTarget.elements.namedItem('title') as HTMLInputElement;
      if (!input.value.trim()) return;
      onChange({ action: 'add', column, title: input.value });
      input.value = '';
    }}>
      <input name="title" placeholder={`+ add to ${columnLabel(column)}`} aria-label={`add a card to ${columnLabel(column)}`} maxLength={200} />
    </form>
  );
}

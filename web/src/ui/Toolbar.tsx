// The Work list's controls (statusd.work_toolbar), the state and tag chips
// the page script fills, and Find everywhere's results (render_found).

import type { ReactNode } from 'react';
import { CHIPS, relTime, SORTS, viewHref, type Hit, type Sel } from '../model';

export interface ToolbarProps {
  q: string;
  setQ: (q: string) => void;
  sort: string;
  setSort: (s: string) => void;
  proj: string;
  setProj: (p: string) => void;
  limit: number;
  limits: number[];
  setLimit: (n: number) => void;
  projects: [string, string][];
  /** the home's bar: find, sort and project in one row, then `chips` (the states), with the limit and `more` (tags) folded behind More */
  folded?: boolean;
  chips?: ReactNode;
  more?: ReactNode;
}

/**
 * The find field filters as it is typed, so Enter (a phone keyboard's Search key, enterKeyHint)
 * has nothing left to start: it closes the keyboard, leaving the results to read (round 75).
 */
const doneTyping = (e: React.FormEvent<HTMLFormElement>) => {
  e.preventDefault();
  const typing = document.activeElement;
  if (typing instanceof HTMLElement && e.currentTarget.contains(typing)) typing.blur();
};

/** The magnifier in the find field, drawn in the theme's quiet colour (shell.css .findwrap). */
const MAGNIFIER = (
  <svg className="findicon" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor"
    strokeWidth="1.7" strokeLinecap="round" aria-hidden="true" focusable="false">
    <circle cx="7" cy="7" r="4.75" /><path d="m10.5 10.5 3.5 3.5" />
  </svg>
);

export function Toolbar(p: ToolbarProps) {
  if (p.folded) {
    return (
      <div className="wbar">
        <form className="toolbar" id="workbar" method="get" action="/" onSubmit={doneTyping}>
          <span className="findwrap">{MAGNIFIER}<input id="filter" type="search" name="q" aria-label="find" autoComplete="off" enterKeyHint="search"
            placeholder="find in this work, and every page ever opened" value={p.q} onChange={(e) => p.setQ(e.target.value)} /></span>
          <SortSelect {...p} /><ProjectSelect {...p} />
        </form>
        {p.chips}
        {p.more && (
          <details className="wfilters">
            <summary>More</summary>
            <div className="wfilterbox"><LimitSelect {...p} />{p.more}</div>
          </details>
        )}
      </div>
    );
  }
  return (
    <form className="toolbar" id="workbar" method="get" action="/" onSubmit={doneTyping}>
      <span className="findwrap">{MAGNIFIER}<input id="filter" type="search" name="q" aria-label="find" autoComplete="off" enterKeyHint="search"
        placeholder="find: filters these items and searches every page ever opened"
        value={p.q} onChange={(e) => p.setQ(e.target.value)} /></span>
      <ViewControls {...p} />
    </form>
  );
}

/** Sort, project and how many the home shows. */
function ViewControls(p: ToolbarProps) {
  return <><SortSelect {...p} /><ProjectSelect {...p} /><LimitSelect {...p} /></>;
}

function SortSelect(p: ToolbarProps) {
  return (
    <span className="selwrap">
    <select id="sort" name="sort" aria-label="sort" value={p.sort} onChange={(e) => p.setSort(e.target.value)}>
      {Object.entries(SORTS).map(([k, v]) => <option key={k} value={k}>{`Sort: ${v}`}</option>)}
    </select></span>
  );
}

function ProjectSelect(p: ToolbarProps) {
  return (
    <span className="selwrap">
    <select id="proj" className="projfilter" aria-label="project" value={p.proj} onChange={(e) => p.setProj(e.target.value)}>
      <option value="">All projects</option>
      {p.projects.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
    </select></span>
  );
}

function LimitSelect(p: ToolbarProps) {
  return (
    <label className="hint">Home shows <span className="selwrap selinline"><select id="limit" name="limit" aria-label="home limit" value={String(p.limit)}
      onChange={(e) => p.setLimit(+e.target.value)}>
      {p.limits.map((n) => <option key={n} value={String(n)}>{n}</option>)}
    </select></span> items, then the least recently touched fold into Idle</label>
  );
}

/** The state chips and the tag chips (`tags` already includes a kept tag no item carries: tagChips). */
export function Chips({ sel, count, tags, onState, onTag, part = 'both' }: {
  sel: Sel; count: Record<string, number>; tags: string[];
  onState: (st: string) => void; onTag: (t: string) => void;
  /** draw only the state chips, only the tag chips, or both */
  part?: 'states' | 'tags' | 'both';
}) {
  return (
    <>
      {part !== 'tags' && <div className="toolbar chips" id="states">
        {CHIPS.map(([st, label]) => {
          const on = st === 'unopened' ? sel.unopened : sel.show.includes(st);
          return (
            <button key={st} type="button" className="chipbtn" aria-pressed={on} onClick={() => onState(st)}>
              {st === 'unopened' && <span className="unseen"></span>}{`${st === 'unopened' ? ' ' : ''}${label} ${count[st] || 0}`}
            </button>
          );
        })}
      </div>}
      {part !== 'states' && <div className="toolbar chips" id="tags">
        {tags.length ? <span className="hint">tags:</span> : null}
        {tags.map((t) => (
          <button key={t} type="button" className="chipbtn" aria-pressed={sel.tag === t} onClick={() => onTag(t)}>{`#${t}`}</button>
        ))}
      </div>}
    </>
  );
}

export function Found({ q, hits, now }: { q: string; hits: Hit[] | null; now: number }) {
  return (
    <section id="found" className="card" hidden={hits === null}>
      {hits === null ? null : !hits.length ? <h2>{`everywhere · no page matches “${q}”`}</h2> : (
        <>
          <h2>{`everywhere · ${hits.length} page${hits.length !== 1 ? 's' : ''} match “${q}”`}</h2>
          {hits.map((h) => (
            <div key={h.key} className="rowline">
              <a className="row" href={viewHref(h.path)}>
                <span className="title">{h.title}</span>
                <span className={`chip ${h.state}`}>{h.state}</span>
                {h.project && <span className="badge">{h.project}</span>}
                {h.updated ? <span className="badge">{relTime(h.updated, now)}</span> : null}
                <span className="go">open →</span>
              </a>
              <a className="hist" href={`/page/${h.key}`}>manage</a>
            </div>
          ))}
        </>
      )}
    </section>
  );
}

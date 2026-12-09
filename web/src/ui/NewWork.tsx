// New work: the dialog the header's + New work opens (statusd._new_work_form,
// _run_picker and the page script's hint), and New project folded under the
// list (statusd._new_project_form).

import { useEffect, useMemo, useRef, useState } from 'react';
import { findEntries, folderPicks, liveProjects, projectHint, type LibraryEntry, type Project } from '../model';
import { DirField } from './DirField';

const NOBODY = 'the session picks its own skill — click to choose one yourself';

/** statusd._run_picker: pick a skill to force; `current` (kind:name) starts chosen and open. */
export function RunPicker({ lib, current = '' }: { lib: LibraryEntry[]; current?: string }) {
  const chosen = lib.find((e) => e.v === current);
  const [q, setQ] = useState('');
  const [val, setVal] = useState(current);
  const [summary, setSummary] = useState(chosen ? 'run ' + chosen.i : NOBODY);
  const [items, setItems] = useState<LibraryEntry[] | null>(null);
  const [shown, setShown] = useState(false);
  const [cur, setCur] = useState(-1);
  const [marked, setMarked] = useState(false);
  const hide = () => {
    setShown(false);
    setCur(-1);
  };
  const find = (v: string) => {
    if (!v.trim()) return hide();
    setCur(-1);
    setMarked(false);
    setItems(findEntries(lib, v));
    setShown(true);
  };
  const pick = (n: number) => {
    if (!items || n < 0 || n >= items.length) return;
    const e = items[n];
    setVal(e.v);
    setQ(e.i);
    hide();
    setSummary('run ' + e.i);
  };
  return (
    <details className="pick" open={chosen ? true : undefined}>
      <summary>{summary}</summary>
      <input type="hidden" name="run" id="runval" value={val} />
      <div className="dirwrap">
        <input id="runq" type="text" autoComplete="off" spellCheck="false" role="combobox"
          aria-expanded={shown} aria-controls="runsug" aria-autocomplete="list"
          placeholder="type to find — build, review, spanish…" value={q}
          onChange={(e) => { setQ(e.target.value); find(e.target.value); }}
          onFocus={(e) => find(e.target.value)}
          onBlur={() => setTimeout(hide, 120)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') return hide();
            if (!shown || !items || !items.length) return;
            if (e.key === 'ArrowDown') { e.preventDefault(); setMarked(true); setCur((cur + 1) % items.length); }
            else if (e.key === 'ArrowUp') { e.preventDefault(); setMarked(true); setCur((cur <= 0 ? items.length : cur) - 1); }
            else if (e.key === 'Enter') { e.preventDefault(); pick(cur < 0 ? 0 : cur); }
            else if (e.key === 'Tab' && items.length === 1) { e.preventDefault(); pick(0); }
          }} />
        <ul id="runsug" className="sug" role="listbox" hidden={!shown}>
          {items && !items.length && <li className="none">nothing installed matches that</li>}
          {items?.map((e, n) => (
            <li key={e.v} role="option" className={marked ? (n === cur ? 'on' : '') : undefined}
              onMouseDown={(ev) => { ev.preventDefault(); pick(n); }}>
              <b>{e.i}</b><span className="hint">{e.d}</span>
            </li>
          ))}
        </ul>
      </div>
      <p className="meta">Leave this alone and the session chooses. <button type="button" id="runclear" className="linky"
        onClick={() => { setVal(''); setQ(''); hide(); setSummary(NOBODY); }}>clear</button></p>
    </details>
  );
}

export interface NewWorkProps {
  open: boolean;
  /** the page was opened with ?parent=: the server marks the dialog to open itself */
  dataOpen?: boolean;
  /** the item to preselect; null keeps what is selected */
  parent: string | null;
  parents: [string, string][];
  projs: Record<string, Project>;
  home: string;
  lib: LibraryEntry[];
  /** what Tags starts with each time the dialog opens: the sidebar's group, if one is chosen */
  tags?: string;
  /** the cadre that will own the work (runnerlib/cadres.py): the one the driver is in */
  cadre?: string;
  /** why the last Start did not reach the server, shown in the dialog */
  error?: string;
  onClose: () => void;
  onSubmit: (form: HTMLFormElement) => void;
}



/** Whether a press or click on the dialog landed outside the window's own box (on its backdrop). */
export function outsideBox(e: { target: EventTarget | null; currentTarget: EventTarget; clientX: number; clientY: number }): boolean {
  if (e.target !== e.currentTarget) return false;
  const r = (e.currentTarget as Element).getBoundingClientRect();
  return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
}

/** A few words inside the box, under the label's question: one instruction above it, not two (round 73). */
export const PLACEHOLDER = 'Describe the work…';

/** The largest file attached to New work, and all of them together (runnerlib/attachments.py). */
export const FILE_MOST = 10 * 1024 * 1024;
export const FILES_MOST_TOTAL = 20 * 1024 * 1024;
export const FILES_MOST = 10;

interface Attached { name: string; size: number; data: string }

const readFile = (file: File) => new Promise<string>((ok, fail) => {
  const r = new FileReader();
  r.onload = () => ok(String(r.result || ''));
  r.onerror = () => fail(r.error);
  r.readAsDataURL(file);
});

const sizeWords = (n: number) => (n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`);

/** The New work dialog the header's + New work (or an item's New work under this) opens. */
export function NewWorkDialog({ open, dataOpen, parent, parents, projs, home, lib, tags = '', cadre = '', error, onClose, onSubmit }: NewWorkProps) {
  const dlg = useRef<HTMLDialogElement>(null);
  const pressedOutside = useRef(false);
  const what = useRef<HTMLTextAreaElement>(null);
  const [dir, setDir] = useState('');
  const [under, setUnder] = useState(parent ?? '');
  const [tagText, setTagText] = useState(tags);
  // files to go with the ask, read as they are picked; each rides in the form as a `file` field
  const [files, setFiles] = useState<Attached[]>([]);
  const [fileNote, setFileNote] = useState('');
  const picker = useRef<HTMLInputElement>(null);
  const addFiles = async (list: FileList | null) => {
    setFileNote('');
    const next = [...files];
    for (const f of [...(list || [])]) {
      if (next.length >= FILES_MOST) { setFileNote(`At most ${FILES_MOST} files.`); break; }
      if (f.size > FILE_MOST) { setFileNote(`${f.name} is larger than ${FILE_MOST / 1024 / 1024} MB.`); continue; }
      if (next.reduce((n, a) => n + a.size, 0) + f.size > FILES_MOST_TOTAL) { setFileNote(`The files would come to more than ${FILES_MOST_TOTAL / 1024 / 1024} MB.`); continue; }
      try { next.push({ name: f.name, size: f.size, data: await readFile(f) }); }
      catch { setFileNote(`${f.name} could not be read.`); }
    }
    setFiles(next);
  };
  useEffect(() => {
    const d = dlg.current;
    if (!d) return;
    if (open) {
      if (parent != null) setUnder(parent);
      setTagText(tags);
      if (d.showModal && !d.open) d.showModal();
      else d.setAttribute('open', ''); // jsdom has no showModal
      what.current?.focus();
    } else if (d.open) d.close();
  }, [open, parent]); // eslint-disable-line react-hooks/exhaustive-deps -- tags are read on opening only: a later change (the fleet arriving) must not wipe what was typed
  const picks = useMemo(() => folderPicks(projs, home), [projs, home]);
  return (
    <dialog id="newwork" ref={dlg} onClose={onClose} data-open={dataOpen ? '' : undefined}
      // a click outside the window (on its backdrop) closes it, like Cadre's other windows; what
      // was typed stays for next time. The backdrop and the window's own padding both report the
      // dialog as their target, so the point must be outside the window's box; a press that began
      // inside (selecting text, then letting go outside) does not count.
      onPointerDown={(e) => { pressedOutside.current = outsideBox(e); }}
      onClick={(e) => { if (pressedOutside.current && outsideBox(e)) dlg.current?.close(); pressedOutside.current = false; }}>
      <form className="newtask" method="post" action="/tasks"
        onSubmit={(e) => { e.preventDefault(); onSubmit(e.currentTarget); }}>
        <h3>Start work</h3>
        {cadre && <input type="hidden" name="cadre" value={cadre} />}
        <label htmlFor="what">What should the agent do?</label>
        <textarea ref={what} id="what" name="text" rows={3} required
          placeholder={PLACEHOLDER}></textarea>
        <div className="nwfiles">
          <input ref={picker} type="file" multiple hidden aria-hidden="true" tabIndex={-1}
            onChange={(e) => { void addFiles(e.currentTarget.files); e.currentTarget.value = ''; }} />
          <button type="button" className="ghost nwattach" onClick={() => picker.current?.click()}>
            <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M21 11.5l-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.6-8.6a3.7 3.7 0 0 1 5.2 5.2l-8.6 8.6a1.8 1.8 0 0 1-2.6-2.6l7.9-7.9" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg>
            Attach files
          </button>
          {files.length > 0 && (
            <ul className="nwfilelist">
              {files.map((f, i) => (
                <li key={`${f.name}-${i}`}>
                  <span className="nwfname">{f.name}</span> <span className="nwfsize">{sizeWords(f.size)}</span>
                  <button type="button" className="nwfremove" aria-label={`Remove ${f.name}`} title="Remove"
                    onClick={() => setFiles(files.filter((_, j) => j !== i))}>
                    <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" focusable="false"><path d="M2 2l6 6M8 2l-6 6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></svg>
                  </button>
                  <input type="hidden" name="file" value={JSON.stringify({ name: f.name, data: f.data })} />
                </li>
              ))}
            </ul>
          )}
          {fileNote && <p className="hint nwfnote" role="status">{fileNote}</p>}
        </div>
        <DirField fid="workdir" lid="worksug" label="Folder it works in" name="cwd" value={dir} onChange={setDir} />
        <div className="sugg">
          {picks.map((d) => <button key={d} type="button" data-dir={d} onClick={() => setDir(d)}>{d}</button>)}
        </div>
        <p className="hint" id="projhint">{projectHint(dir, home, projs)}</p>
        <label htmlFor="under">Put it under an item (optional)</label>
        <span className="selwrap">
          <select id="under" name="parent" value={under} onChange={(e) => setUnder(e.target.value)}>
            <option value="">New item of its own</option>
            {parents.map(([k, t]) => <option key={k} value={k}>{[...t].slice(0, 90).join('')}</option>)}
          </select>
        </span>
        <label htmlFor="newtags">Tags</label>
        <input id="newtags" name="tags" placeholder="comma separated, e.g. cadre, ux" value={tagText}
          onChange={(e) => setTagText(e.target.value)} />
        <label>Use a skill (optional)</label>
        <RunPicker lib={lib} />
        {error && <p className="notice">{error}</p>}
        <div className="dlgacts">
          <button type="button" className="ghost" id="cancelwork" onClick={() => dlg.current?.close()}>Cancel</button>
          <button type="submit" className="primary">Start</button>
        </div>
      </form>
    </dialog>
  );
}

/** New project, folded under the list; a plain form post that lands on the new project's page. */
export function NewProjectForm({ projs }: { projs: Record<string, Project> }) {
  const [dir, setDir] = useState('');
  return (
    <details className="card newproject">
      <summary className="meta">New project — a durable home for work, kept on the fleet until you archive it</summary>
      <form className="newtask" method="post" action="/projects">
        <div className="row"><input name="name" required maxLength={64} placeholder="name, e.g. Cadre" /></div>
        <DirField fid="dir1" lid="dirsug" label="Working directory" value={dir} onChange={setDir} />
        <div className="row">
          <select name="group" defaultValue="">
            <option value="">no group</option>
            {liveProjects(projs).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <input name="context" type="text" placeholder="context store path (optional): a folder with brief.md and decisions/" />
          <button type="submit">Create</button>
        </div>
      </form>
    </details>
  );
}

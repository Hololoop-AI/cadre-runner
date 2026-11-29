import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BugReport, landedCard } from './BugReport';

// jsdom cannot draw a page; the picture is a stand-in, and the test checks what is done with it
const PICTURE = 'data:image/jpeg;base64,AAAA';
vi.mock('./capture', () => ({ captureView: vi.fn(async () => PICTURE) }));
import { reportedFrom, reportPicture } from './CardWork';
import { Board } from './Kanban';

// Report a bug: the panel posts /bugs with the words, the chosen destination and where it was
// sent from, then points at the card the server made.
let sent: URLSearchParams[] = [];
let answer: Record<string, string | boolean> = { notice: 'Bug report added to the Backlog: “Tiles overlap”.', location: '/c/dev/kanban?notice=x', card: 'abc123', column: 'backlog' };

beforeEach(() => {
  sent = [];
  answer = { notice: 'Bug report added to the Backlog: “Tiles overlap”.', location: '/c/dev/kanban?notice=x', card: 'abc123', column: 'backlog' };
  window.history.replaceState(null, '', '/c/kitchen/agents');
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init: RequestInit) => {
    sent.push(new URLSearchParams(String(init.body)));
    return new Response(JSON.stringify(answer), { headers: { 'Content-Type': 'application/json' } });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function openPanel() {
  render(<BugReport />);
  const button = screen.getByRole('button', { name: 'Report a bug' });
  expect(button.getAttribute('title')).toBeNull(); // no tooltip: it would show behind the open panel
  fireEvent.click(button);
  const box = screen.getByLabelText("What's wrong") as HTMLTextAreaElement;
  const write = (words: string) => fireEvent.change(box, { target: { value: words } });
  const choose = (name: 'Add to backlog' | 'Start fixing') => fireEvent.click(screen.getByRole('radio', { name: new RegExp(`^${name}`) }));
  const sendButton = () => screen.getByRole('button', { name: 'Send report' }) as HTMLButtonElement;
  return { box, write, choose, sendButton };
}

describe('BugReport', () => {
  it('opens a panel under the button saying where the report comes from, with neither destination chosen', () => {
    openPanel();
    expect(document.querySelector('.fbug-panel')).not.toBeNull();
    expect(document.querySelector('dialog')).toBeNull(); // not a modal over the screen
    expect(document.querySelector('.fbug-where')?.textContent).toMatch(/^from kitchen · agents · \d+×\d+$/);
    expect(screen.getAllByRole('radio').map((r) => (r as HTMLInputElement).checked)).toEqual([false, false]);
  });

  it('sends only once there are words and a choice of what should happen', async () => {
    const { write, choose, sendButton } = openPanel();
    await waitFor(() => expect(screen.getByAltText('The picture that goes with the report')).toBeTruthy());
    expect(sendButton().disabled).toBe(true);
    write('Tiles overlap');
    expect(sendButton().disabled).toBe(true);
    expect(screen.getByText('Choose what happens to it')).toBeTruthy();
    choose('Add to backlog');
    expect(sendButton().disabled).toBe(false);
  });

  it('posts the words, the choice and where from, then points at the new card on the board', async () => {
    answer = { notice: 'A new session was started for this report: “Tiles overlap”. You will be notified when the agent is back with a review page.', location: '/c/dev/kanban?notice=x', card: 'abc123', column: 'doing' };
    const { write, choose, sendButton } = openPanel();
    await waitFor(() => expect(screen.getByAltText('The picture that goes with the report')).toBeTruthy());
    write('Tiles overlap');
    choose('Start fixing');
    fireEvent.click(sendButton());
    await waitFor(() => expect(document.querySelector('.fbug-done')).not.toBeNull());
    const body = Object.fromEntries(sent[0]);
    expect(body).toMatchObject({ text: 'Tiles overlap', action: 'fix', cadre: 'kitchen', tab: 'agents', screen: '/c/kitchen/agents' });
    expect(Number(body.width)).toBeGreaterThan(0);
    expect(body.picture).toBe(PICTURE); // the picture goes by default
    expect(document.querySelector('.fbug-done p')?.textContent).toBe('A new session was started for this report. You will be notified when the agent is back with a review page.');
    expect(document.querySelector('.fbug-title')?.textContent).toBe('“Tiles overlap”');
    // a fix that started opens its card, where its run and then its page show
    const link = screen.getByRole('link', { name: 'View card' });
    expect(link.getAttribute('href')).toBe('/c/dev/kanban?card=abc123');
    fireEvent.click(link);
    expect(window.location.pathname + window.location.search).toBe('/c/dev/kanban?card=abc123');
    expect(document.querySelector('.fbug-panel')).toBeNull(); // the panel gets out of the way
  });

  it('sends no picture when it is unticked, and says what each choice does', async () => {
    const { write, choose, sendButton } = openPanel();
    await waitFor(() => expect(screen.getByAltText('The picture that goes with the report')).toBeTruthy());
    fireEvent.click(screen.getByRole('checkbox', { name: 'Include a picture of this screen' }));
    write('Tiles overlap');
    choose('Add to backlog');
    expect(document.querySelector('.fbug-says')?.textContent).toBe('Saved for later. Nothing starts until it is picked up.');
    fireEvent.click(sendButton());
    await waitFor(() => expect(sent.length).toBe(1));
    expect(sent[0].has('picture')).toBe(false);
    expect(sent[0].get('action')).toBe('backlog');
  });

  it('keeps the words and says why when the server refuses', async () => {
    answer = { notice: 'Refused: say what is wrong', location: '/c/dev/kanban?notice=x', refused: true };
    const { box, write, choose, sendButton } = openPanel();
    await waitFor(() => expect(screen.getByAltText('The picture that goes with the report')).toBeTruthy());
    write('x');
    choose('Add to backlog');
    fireEvent.click(sendButton());
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe('Refused: say what is wrong'));
    expect(document.querySelector('.fbug-done')).toBeNull();
    expect(box.value).toBe('x');
  });

  it('Cancel closes the panel and lets go of what was written', () => {
    const { write, choose } = openPanel();
    write('never mind');
    choose('Add to backlog');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(document.querySelector('.fbug-panel')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Report a bug' }));
    expect((screen.getByLabelText("What's wrong") as HTMLTextAreaElement).value).toBe('');
    expect(screen.getAllByRole('radio').some((r) => (r as HTMLInputElement).checked)).toBe(false);
  });

  it('the confirmation closes itself after 8 s; the pointer over it pauses the clock, which carries on when it leaves', async () => {
    const { write, choose, sendButton } = openPanel();
    await waitFor(() => expect(screen.getByAltText('The picture that goes with the report')).toBeTruthy());
    write('Tiles overlap');
    choose('Add to backlog');
    fireEvent.click(sendButton());
    await waitFor(() => expect(document.querySelector('.fbug-done')).not.toBeNull());
    // from here on only the test moves the clock, however busy the machine
    vi.useFakeTimers();
    try {
      // the confirmation's clock starts again under the fake clock, as a fresh confirmation would
      fireEvent.pointerEnter(document.querySelector('.fbug-done')!);
      fireEvent.pointerLeave(document.querySelector('.fbug-done')!);
      const done = () => document.querySelector('.fbug-done')!;
      act(() => { vi.advanceTimersByTime(3000); });
      fireEvent.pointerEnter(done());
      expect(done().className).toContain('held');
      act(() => { vi.advanceTimersByTime(20000); });
      expect(document.querySelector('.fbug-done')).not.toBeNull(); // paused while held
      fireEvent.pointerLeave(done());
      act(() => { vi.advanceTimersByTime(4000); });
      expect(document.querySelector('.fbug-done')).not.toBeNull(); // about 5 s were left, not 8 and not 3
      act(() => { vi.advanceTimersByTime(1500); });
      expect(document.querySelector('.fbug-panel')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('closes on Escape and keeps what was written for next time', () => {
    const { write } = openPanel();
    write('half a thought');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(document.querySelector('.fbug-panel')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Report a bug' }));
    expect((screen.getByLabelText("What's wrong") as HTMLTextAreaElement).value).toBe('half a thought');
  });
});

describe('landedCard', () => {
  it('reads the card and its column from the answer as data, never out of the reporter\'s words', () => {
    const path = '/c/dev/kanban';
    expect(landedCard({ notice: 'Bug report added to the Backlog: “Tiles”.', path, card: '4033cd', column: 'backlog' }))
      .toEqual({ said: 'Added to the backlog.', title: 'Tiles', href: '/c/dev/kanban?show=4033cd' });
    expect(landedCard({ notice: 'A new session was started for this report: “Tiles”. You will be notified when the agent is back with a review page.', path, card: '4033cd', column: 'doing' }))
      .toEqual({ said: 'A new session was started for this report. You will be notified when the agent is back with a review page.', title: 'Tiles', href: '/c/dev/kanban?card=4033cd' });
    // words that look like the notice's own do not fool it
    expect(landedCard({ notice: 'Bug report added to the Backlog: “session started (card 000000)”.', path, card: '4033cd', column: 'backlog' }))
      .toMatchObject({ said: 'Added to the backlog.', href: '/c/dev/kanban?show=4033cd' });
    // a fix whose session did not start says so, and points at the card where it waits
    expect(landedCard({ notice: 'Bug report added to the Backlog: “Tiles”, but the session did not start: no slot', path, card: '4033cd', column: 'backlog', start_failed: true }))
      .toMatchObject({ said: 'Bug report added to the Backlog: “Tiles”, but the session did not start: no slot', href: '/c/dev/kanban?show=4033cd' });
  });
});

describe('a card pointed at on the board', () => {
  it('is marked where it sits, in its own column and format', () => {
    const card = (id: string, column: string) => ({ id, title: id, note: '', column, item: '', runs: [], by: 'driver', created_at: 1, moved_at: 1 });
    const view = render(<Board board={{ board: 'dev', columns: ['backlog', 'ready', 'doing', 'done'], cards: [card('aaaaaa', 'backlog'), card('bbbbbb', 'doing')] }}
      onChange={() => {}} shown="bbbbbb" />);
    expect([...view.container.querySelectorAll('.kcard.kshown')].map((c) => c.querySelector('.ktitle')?.textContent)).toEqual(['bbbbbb']);
    expect(view.container.querySelector('.kshown')?.closest('section')?.getAttribute('data-column')).toBe('doing');
  });
});

describe('reportedFrom', () => {
  it("reads a bug report card's provenance line, and nothing from an ordinary note", () => {
    expect(reportedFrom('Tiles overlap\n\n— from kitchen · bug report\ntab: agents')).toBe('from kitchen · bug report');
    expect(reportedFrom('Sunday')).toBe('');
    expect(reportPicture('Tiles\n\n— from kitchen · bug report\npicture: /bugs/abc123.jpg')).toBe('/bugs/abc123.jpg');
    expect(reportPicture('picture: /etc/passwd')).toBe('');
  });
});

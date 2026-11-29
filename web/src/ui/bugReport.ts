// What a bug report is, apart from how it is drawn: its colour, its two outcomes, how big its
// picture may be, and what to say once the server has filed it. The fleet's bug panel
// (BugReport.tsx) and reports from a review page (PageReport.ts) both use these.

export type Action = 'backlog' | 'fix';

/** The one colour a bug report wears (decided on the fleet touch-ups review page). */
export const BUG_COLOR = '#d28a37';
/** The two outcomes of a report, said as what happens next; where it is kept is the system's business. */
export const CHOICES: { action: Action; label: string; says: string }[] = [
  { action: 'fix', label: 'Start fixing', says: 'An agent starts on it now and brings you a page to review.' },
  { action: 'backlog', label: 'Add to backlog', says: 'Saved for later. Nothing starts until it is picked up.' },
];
/**
 * What to say once a report is filed, and where its card is, from what the server answered as
 * data (never read back out of its sentence, which carries the reporter's own words). A fix that
 * started opens the card with its run (where the run's page appears); one kept for later is
 * pointed at on the board. A session that did not start (`start_failed`) says so in the server's own words.
 */
export function landedCard(landed: { notice: string; path: string; card?: string; column?: string; start_failed?: boolean }): { said: string; title: string; href: string } {
  const { notice, path, card = '', column = '', start_failed: startFailed = false } = landed;
  const title = /“(.*)”/.exec(notice)?.[1] || '';
  const started = column === 'doing';
  const said = started ? 'A new session was started for this report. You will be notified when the agent is back with a review page.'
    : startFailed ? notice : 'Added to the backlog.';
  return { said, title, href: !card ? path : started ? `${path}?card=${card}` : `${path}?show=${card}` };
}

/** The largest picture sent, as a data: URL; the server takes at most 3 MB of image. */
export const PICTURE_MOST = 3_900_000;


// New work's words, measured in a real browser: the bar as the app draws it (Header, with the
// bug and bell TopBar adds and a phone's menu button), styled by the app's own stylesheets and the
// width rules needRules makes, laid out by Chromium at every phone and tablet width. At each width
// it checks two things against what the browser measures, not against the rule's own numbers:
// - the words never show where they do not fit (the bar would overflow, or the title be cut short);
// - they do show wherever they fit with room to spare (8 px), so a too-cautious rule fails too
//   (driver, 16 Dec 2026: on a 390 px phone Cadre.holo showed only the +, though its words fit).
// And the three buttons at the right end are evenly spaced (the bell once sat 2 px further out).
// Needs Chromium from Playwright's cache; skipped without it, like the other browser checks.
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { NotificationCenter } from './Bell';
import { Header, needRules, newWorkFitFor, TITLE_FONT } from './Header';

function chromiumPath(): string {
  const root = `${homedir()}/.cache/ms-playwright`;
  if (!existsSync(root)) return '';
  const dir = readdirSync(root).filter((d) => /^chromium-\d+$/.test(d)).sort().pop();
  const exe = dir ? `${root}/${dir}/chrome-linux64/chrome` : '';
  return exe && existsSync(exe) ? exe : '';
}
const chrome = chromiumPath();

const sheet = (name: string) => readFileSync(new URL(name, import.meta.url), 'utf8');
const css = ['fleet.css', 'scrollbars.css', 'shell.css', 'groups.css', 'bug.css', 'bell.css'].map(sheet).join('\n');
const menu = <button type="button" className="cmenu" aria-label="Menu">≡</button>;

/** The page around the bar, as the app nests it: body.home > #root > .cmainwrap > .wrap.cdash. */
function page(groupName: string, cost = true): string {
  // the bell draws only inside the app's notification center, as in the app
  const bar = renderToStaticMarkup(
    <NotificationCenter>
      <Header weekUsd={cost ? 6190 : undefined} live="on" snapshot="" onNewWork={() => {}} groupName={groupName} menu={menu} links={false} />
    </NotificationCenter>,
  );
  return `<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
<style>${css}</style><style id="nwfit-rules">${needRules()}</style></head>
<body class="home cadre"><div id="root"><div class="cmainwrap"><div class="wrap cdash">${bar}</div></div></div></body></html>`;
}

/** In the page: whether the words show, whether the bar fits with them, and the right-end gaps. */
const MEASURE = `(() => {
  const h = document.querySelector('header');
  const label = h.querySelector('#newworkbtn .nwlabel');
  const shown = label.getBoundingClientRect().width > 2;
  const parts = ['#newworkbtn', '.fbug', '.fbell'].map((s) => h.querySelector(s).getBoundingClientRect());
  const gaps = [Math.round(parts[1].left - parts[0].right), Math.round(parts[2].left - parts[1].right)];
  // the words as they are drawn: the width rules off, nothing else changed
  const rules = document.getElementById('nwfit-rules');
  const text = rules.textContent;
  rules.textContent = '';
  const kids = [...h.children].filter((e) => e.getClientRects().length).map((e) => e.getBoundingClientRect())
    .filter((r) => r.width > 0).sort((a, b) => a.left - b.left);
  let overlap = false;
  for (let i = 1; i < kids.length; i++) if (kids[i].left < kids[i - 1].right - 1) overlap = true;
  // the whole title shows: nothing in it cut to an ellipsis
  const h1 = h.querySelector('h1');
  const cut = [h1, ...h1.querySelectorAll('*')].some((e) => e.scrollWidth > e.clientWidth + 1);
  const fits = h.scrollWidth <= h.clientWidth + 1 && !overlap && !cut && Math.max(...kids.map((r) => r.right)) <= innerWidth;
  rules.textContent = text;
  return { shown, fits, gaps };
})()`;

describe.skipIf(!chrome)('New work on a phone, measured', () => {
  it('shows its words exactly where they fit, and the right-end buttons are evenly spaced', async () => {
    const { chromium } = await import('playwright-core');
    const browser = await chromium.launch({ executablePath: chrome });
    const problems: string[] = [];
    try {
      for (const [group, cost] of [['', true], ['dev', true], ['holo', true], ['Other', true], ['personal', true], ['dev', false], ['personal', false]] as const) {
        const ctx = await browser.newContext({ viewport: { width: 320, height: 700 }, isMobile: true });
        const tab = await ctx.newPage();
        await tab.setContent(page(group, cost));
        // the bar's classes from the title as this browser draws it, as the app decides them in a phone
        const title = `Cadre${group ? '.' + group : ''}`;
        const width = (await tab.evaluate(
          ([t, font]) => { const c = document.createElement('canvas').getContext('2d')!; c.font = font; return c.measureText(t).width; },
          [title, TITLE_FONT],
        )) as number;
        const classes = newWorkFitFor(width, cost, false);
        await tab.evaluate((c) => { document.querySelector('header')!.className = c; }, classes);
        let fitRun = 0;
        for (let w = 320; w <= 640; w += 2) {
          await tab.setViewportSize({ width: w, height: 700 });
          const m = (await tab.evaluate(MEASURE)) as { shown: boolean; fits: boolean; gaps: number[] };
          fitRun = m.fits ? fitRun + 2 : 0;
          const name = `Cadre${group ? '.' + group : ''}${cost ? '' : ' (no cost link)'} at ${w}px`;
          if (m.shown && !m.fits) problems.push(`${name}: the words show but do not fit`);
          if (!m.shown && fitRun > 8) problems.push(`${name}: the words fit (for ${fitRun} px) but only the + shows`);
          if (m.gaps[0] !== m.gaps[1]) problems.push(`${name}: uneven gaps ${m.gaps.join(' and ')}`);
        }
        await ctx.close();
      }
    } finally {
      await browser.close();
    }
    expect(problems).toEqual([]);
  }, 180_000);
});

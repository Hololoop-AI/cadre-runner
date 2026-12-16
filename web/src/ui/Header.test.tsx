import { describe, expect, it } from 'vitest';
import { needRules, newWorkFit } from './Header';

// New work's words or its + are decided from the title before anything is drawn
describe('where New work keeps its words', () => {
  it('needs a wider screen for a longer title', () => {
    const p = (t: string) => Number(/nwfit-p(\d+)/.exec(newWorkFit(t))![1]);
    expect(p('Cadre.dev')).toBeLessThan(p('Cadre.personal'));
    expect(p('Cadre')).toBe(350);
    expect(p('Cadre.a-really-long-domain-name')).toBe(490);
  });
  it('has a width rule for every class it can name', () => {
    const css = needRules();
    for (let w = 330; w <= 490; w += 10) expect(css).toContain(`header.nwfit-p${w} #newworkbtn .nwlabel`);
    for (let w = 490; w <= 650; w += 10) expect(css).toContain(`header.nwfit-w${w} #newworkbtn .nwlabel`);
    expect(css).toContain('@media (max-width:379px){header.nwfit-p380');
    expect(css).toContain('@media (max-width:480px){header.nwfit-p490');
    expect(css).toContain('@media (min-width:481px) and (max-width:640px){header.nwfit-w650');
  });
});

// New work, Report a bug and the bell sit the header's own gap apart (fleet.css), the same gap
// between each pair at every width: no rule gives one of them a margin of its own beside it.
import { readFileSync } from 'node:fs';

// the stylesheets as written (vitest hands a test an empty string for `?raw` CSS)
const css = (name: string) => readFileSync(new URL(name, import.meta.url), 'utf8');

describe('the bar buttons are evenly spaced', () => {
  const rules = (css: string) => [...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)]
    .map((m) => ({ selectors: m[1].split(',').map((s) => s.trim()), body: m[2] }));
  const all = [...['bell.css', 'bug.css', 'fleet.css', 'shell.css', 'groups.css'].map(css), needRules()].flatMap(rules);
  // the element a selector styles is its last compound: `.fbug + .fbell` styles the bell
  const styles = (sel: string, item: string) => sel.split(/[\s>+~]+/).filter(Boolean).at(-1) === item;

  it('reads every stylesheet', () => {
    expect(all.some((r) => r.selectors.includes('.fbug'))).toBe(true);
    expect(all.some((r) => r.selectors.includes('#newworkbtn'))).toBe(true);
  });
  it('gives none of them a margin beside it but the one that pushes them right', () => {
    for (const item of ['#newworkbtn', '.fbug', '.fbell']) {
      for (const r of all.filter((r) => r.selectors.some((s) => styles(s, item)))) {
        for (const [, prop, value] of r.body.matchAll(/(margin(?:-left|-right|-inline[a-z-]*)?)\s*:\s*([^;]+)/g)) {
          expect(`${r.selectors.join(',')} ${prop}:${value.trim()}`).toMatch(/margin-left:(auto|0(px)?)$/);
        }
      }
    }
  });
  it('lets the bell follow Report a bug by the header gap alone', () => {
    const after = all.find((r) => r.selectors.includes('.fbug + .fbell'));
    expect(after?.body).toMatch(/margin-left:\s*0(px)?\b/);
  });
});

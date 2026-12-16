import { describe, expect, it } from 'vitest';
import { needRules, newWorkFit } from './Header';

// New work's words or its + are decided from the title before anything is drawn; whether that
// decision matches the drawn bar is measured in a browser in Header.layout.test.tsx
describe('where New work keeps its words', () => {
  const cls = (t: string, kind: string, links = false) =>
    Number(new RegExp(`nwfit-${kind}(\\d+)`).exec(newWorkFit(t, true, links))![1]);
  it('needs a wider screen for a longer title, in every layout of the bar', () => {
    for (const kind of ['n', 'p', 'w']) expect(cls('Cadre', kind)).toBeLessThan(cls('Cadre.a-long-name', kind));
    expect(cls('Cadre.holo', 'r', true)).toBeGreaterThan(650);
  });
  it('has a width rule for every class it can name', () => {
    const css = needRules();
    for (const title of ['Cadre', 'Cadre.dev', 'Cadre.holo', 'Cadre.a-really-long-domain-name'])
      for (const [cost, links] of [[true, true], [true, false], [false, false]])
        for (const c of newWorkFit(title, cost, links).split(' ')) expect(css).toContain(`header.${c} #newworkbtn .nwlabel`);
  });
  it('leaves a bar without the board links alone beside the rail', () => {
    expect(newWorkFit('Cadre.dev', true, false)).not.toMatch(/nwfit-r/);
    expect(needRules()).not.toMatch(/max-width:649px/);
  });
});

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

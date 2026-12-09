import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render } from '@testing-library/react';
import { Toolbar } from './Toolbar';

afterEach(cleanup);

const props = { q: 'stir fry', setQ: () => {}, sort: '', setSort: () => {}, proj: '', setProj: () => {}, limit: 50, limits: [50], setLimit: () => {}, projects: [] };

describe('the Work list find field', () => {
  for (const folded of [true, false]) {
    it(`asks the keyboard for a Search key, and Enter closes the keyboard${folded ? ' (home bar)' : ''}`, () => {
      render(<Toolbar {...props} folded={folded} />);
      const find = document.querySelector<HTMLInputElement>('#filter')!;
      expect(find.getAttribute('enterkeyhint')).toBe('search');
      find.focus();
      expect(document.activeElement).toBe(find);
      fireEvent.submit(find.form!);
      expect(document.activeElement).not.toBe(find);
      expect(find.value).toBe('stir fry'); // the results stay
    });
  }
});

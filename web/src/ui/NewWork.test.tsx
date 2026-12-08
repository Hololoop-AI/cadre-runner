import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { NewWorkDialog, outsideBox } from './NewWork';

afterEach(cleanup);

const dialog = (onSubmit = vi.fn()) => {
  render(<NewWorkDialog open dataOpen={false} parent={null} parents={[]} projs={{}} home="" lib={[]} error=""
    onClose={() => {}} onSubmit={onSubmit} />);
  return onSubmit;
};

describe('New work', () => {
  it('asks for work with its label alone', () => {
    dialog();
    const ask = screen.getByLabelText('What should the agent do?');
    // one instruction above the box (its label), a few words inside it (round 73)
    expect(ask.getAttribute('placeholder')).toBe('Describe the work…');
    expect(document.getElementById('whathint')).toBeNull();
  });

  it('attaches files, lists them, sends each with the form, and lets one be removed', async () => {
    const onSubmit = dialog();
    const input = document.querySelector<HTMLInputElement>('dialog#newwork input[type=file]')!;
    const files = [new File(['day 1'], 'itinerary.txt', { type: 'text/plain' }), new File(['x'], 'map.png', { type: 'image/png' })];
    await act(async () => { fireEvent.change(input, { target: { files } }); });
    await vi.waitFor(() => expect(screen.getByText('map.png')).toBeTruthy());
    const sent = () => [...document.querySelectorAll<HTMLInputElement>('input[name=file]')].map((i) => JSON.parse(i.value));
    expect(sent().map((f) => f.name)).toEqual(['itinerary.txt', 'map.png']);
    expect(sent()[0].data).toMatch(/^data:text\/plain;base64,/);
    fireEvent.click(screen.getByLabelText('Remove itinerary.txt'));
    expect(sent().map((f) => f.name)).toEqual(['map.png']);
    fireEvent.change(screen.getByLabelText('What should the agent do?'), { target: { value: 'Plan the trip' } });
    fireEvent.submit(document.querySelector('form.newtask')!);
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it('says so, and leaves a file out, when it is too large', async () => {
    dialog();
    const input = document.querySelector<HTMLInputElement>('dialog#newwork input[type=file]')!;
    const big = new File(['x'], 'huge.bin');
    Object.defineProperty(big, 'size', { value: 11 * 1024 * 1024 });
    await act(async () => { fireEvent.change(input, { target: { files: [big] } }); });
    expect(screen.getByRole('status').textContent).toBe('huge.bin is larger than 10 MB.');
    expect(document.querySelectorAll('input[name=file]').length).toBe(0);
  });

  it('closes on a click outside it, but not when a press began inside', () => {
    const onClose = vi.fn();
    render(<NewWorkDialog open dataOpen={false} parent={null} parents={[]} projs={{}} home="" lib={[]} error=""
      onClose={onClose} onSubmit={vi.fn()} />);
    const d = document.querySelector<HTMLDialogElement>('dialog#newwork')!;
    const closed = vi.fn(() => { onClose(); });
    Object.defineProperty(d, 'close', { configurable: true, value: closed }); // jsdom's dialog has no close
    // a selection dragged from the text field out onto the backdrop
    fireEvent.pointerDown(screen.getByLabelText('What should the agent do?'));
    fireEvent.click(d, { clientX: 20, clientY: 20 });
    expect(closed).not.toHaveBeenCalled();
    // a press and release on the backdrop, outside the window's box
    d.getBoundingClientRect = () => ({ left: 100, right: 300, top: 100, bottom: 400, width: 200, height: 300, x: 100, y: 100, toJSON() {} }) as DOMRect;
    fireEvent.pointerDown(d, { clientX: 20, clientY: 20 });
    fireEvent.click(d, { clientX: 20, clientY: 20 });
    expect(closed).toHaveBeenCalledTimes(1);
    // a click inside the window does nothing
    fireEvent.pointerDown(screen.getByLabelText('What should the agent do?'));
    fireEvent.click(screen.getByLabelText('What should the agent do?'));
    expect(closed).toHaveBeenCalledTimes(1);
  });

  it('a click on the window padding is inside it', () => {
    const d = document.createElement('dialog');
    d.getBoundingClientRect = () => ({ left: 100, right: 300, top: 100, bottom: 400, width: 200, height: 300, x: 100, y: 100, toJSON() {} }) as DOMRect;
    expect(outsideBox({ target: d, currentTarget: d, clientX: 105, clientY: 105 })).toBe(false);
    expect(outsideBox({ target: d, currentTarget: d, clientX: 50, clientY: 200 })).toBe(true);
    const field = document.createElement('textarea');
    expect(outsideBox({ target: field, currentTarget: d, clientX: 50, clientY: 200 })).toBe(false);
  });
});

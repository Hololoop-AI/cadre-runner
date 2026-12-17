import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// On a review page every click lands in the framed page, so this window never
// sees one; the browser still counts it here (navigator.userActivation). The
// chime must start from that, and never before the reader touched anything.
class FakeAudio {
  static made = 0;
  static last: FakeAudio | null = null;
  state: 'suspended' | 'running';
  constructor() { FakeAudio.made++; FakeAudio.last = this; this.state = activated && !strict ? 'running' : 'suspended'; }
  currentTime = 0;
  destination = {};
  // as in a browser, the sound runs only once the promise settles
  async resume() {
    const allowed = activated && (!strict || clickedHere) && resumeAllowedNow;
    await null;
    if (allowed) this.state = 'running';
  }
}
// every node, parameter and method a Web Audio graph touches: accepts anything, does nothing
const anything: object = new Proxy(function () {}, { get: (_, key) => (key === 'then' ? undefined : anything), apply: () => anything, set: () => true });
for (const make of ['createOscillator', 'createGain', 'createBiquadFilter', 'createDynamicsCompressor']) {
  (FakeAudio.prototype as unknown as Record<string, () => object>)[make] = () => anything;
}
let activated = false;
// a browser that wants a click in this very window: resume() does nothing for a click elsewhere
let strict = false;
let clickedHere = false;
// a browser (iOS) that resumes a paused sound only when asked during a gesture: false outside one
let resumeAllowedNow = true;
const audio = () => FakeAudio.last as FakeAudio;
let stops: (() => void)[] = [];

async function chime() {
  vi.resetModules();
  return import('./chime');
}

beforeEach(() => {
  activated = false;
  strict = false;
  clickedHere = false;
  resumeAllowedNow = true;
  FakeAudio.made = 0;
  FakeAudio.last = null;
  vi.stubGlobal('AudioContext', FakeAudio);
  Object.defineProperty(navigator, 'userActivation', { configurable: true, get: () => ({ hasBeenActive: activated, isActive: activated }) });
});
afterEach(() => {
  stops.forEach((stop) => stop());
  stops = [];
  vi.unstubAllGlobals();
  delete (navigator as unknown as Record<string, unknown>).userActivation;
});
const settle = () => new Promise((r) => setTimeout(r, 0));

describe('the chime on a review page, where every click lands in the framed page', () => {
  it('starts when focus moves into the page after a click there', async () => {
    const { keepChimeAwake, playChime } = await chime();
    stops.push(keepChimeAwake());
    expect(playChime()).toBe(false);
    activated = true; // the reader clicked in the framed page...
    window.dispatchEvent(new Event('blur')); // ...which took focus out of this window
    await settle();
    expect(FakeAudio.made).toBe(1);
    expect(playChime()).toBe(true);
  });

  it('a window left before any click (another tab) makes no sound', async () => {
    const { keepChimeAwake, playChime } = await chime();
    stops.push(keepChimeAwake());
    window.dispatchEvent(new Event('blur'));
    expect(FakeAudio.made).toBe(0);
    expect(playChime()).toBe(false);
    expect(FakeAudio.made).toBe(0);
  });

  it('with no focus change, the chime that is due makes the sound itself once the reader has clicked', async () => {
    const { playChime } = await chime();
    activated = true;
    expect(playChime()).toBe(true);
    expect(FakeAudio.made).toBe(1);
  });

  it('a click in this window wakes it', async () => {
    const { keepChimeAwake, playChime } = await chime();
    stops.push(keepChimeAwake());
    activated = true;
    document.dispatchEvent(new Event('pointerdown'));
    await settle();
    expect(playChime('problem')).toBe(true);
  });

  it('a browser that wants a click in this window wakes on one after a click in the page', async () => {
    const { keepChimeAwake, playChime } = await chime();
    strict = true;
    stops.push(keepChimeAwake());
    activated = true;
    window.dispatchEvent(new Event('blur'));
    await settle();
    expect(playChime()).toBe(false); // suspended: this browser wants a click here
    clickedHere = true;
    document.dispatchEvent(new Event('pointerdown'));
    await settle();
    expect(playChime()).toBe(true);
  });

  it('a chime due while the sound is still suspended asks to resume it, for the next one', async () => {
    const { playChime } = await chime();
    strict = true;
    activated = true;
    expect(playChime()).toBe(false);
    clickedHere = true; // the reader then clicks in this window
    expect(playChime()).toBe(false); // this chime is still too early, but it asks to resume...
    await settle();
    expect(playChime()).toBe(true); // ...so the next one rings
  });

  it('a sound the browser paused after it ran wakes on the next click, not only the first', async () => {
    const { keepChimeAwake, playChime } = await chime();
    stops.push(keepChimeAwake());
    activated = true;
    document.dispatchEvent(new Event('pointerdown'));
    await settle();
    expect(playChime()).toBe(true);
    audio().state = 'suspended'; // a phone's screen went off
    resumeAllowedNow = false; // and this browser resumes only inside a gesture
    expect(playChime()).toBe(false);
    await settle();
    expect(playChime()).toBe(false); // the chime alone cannot wake it
    resumeAllowedNow = true; // the reader taps
    document.dispatchEvent(new Event('click'));
    resumeAllowedNow = false;
    await settle();
    expect(playChime()).toBe(true);
  });

  it('a sound the browser paused wakes when the tab is shown again', async () => {
    const { keepChimeAwake, playChime } = await chime();
    stops.push(keepChimeAwake());
    activated = true;
    window.dispatchEvent(new Event('blur'));
    await settle();
    audio().state = 'suspended';
    document.dispatchEvent(new Event('visibilitychange'));
    await settle();
    expect(playChime()).toBe(true);
  });

  it('showing the tab never starts sound before the reader touched the page', async () => {
    const { keepChimeAwake } = await chime();
    stops.push(keepChimeAwake());
    document.dispatchEvent(new Event('visibilitychange'));
    expect(FakeAudio.made).toBe(0);
  });

  it('a sound the browser closed is made again', async () => {
    const { keepChimeAwake, playChime } = await chime();
    stops.push(keepChimeAwake());
    activated = true;
    document.dispatchEvent(new Event('pointerdown'));
    await settle();
    (audio() as unknown as { state: string }).state = 'closed';
    expect(playChime()).toBe(true);
    expect(FakeAudio.made).toBe(2);
  });

  it('a browser without navigator.userActivation wakes on a click here, and not before', async () => {
    const { keepChimeAwake, playChime } = await chime();
    delete (navigator as unknown as Record<string, unknown>).userActivation;
    activated = true; // (the fake audio's own permission)
    stops.push(keepChimeAwake());
    expect(playChime()).toBe(false);
    document.dispatchEvent(new Event('visibilitychange'));
    expect(FakeAudio.made).toBe(0);
    document.dispatchEvent(new Event('pointerdown'));
    await settle();
    expect(playChime()).toBe(true);
  });
});

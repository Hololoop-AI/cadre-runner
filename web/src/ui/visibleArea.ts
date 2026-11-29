// The part of the screen that shows, as CSS variables on <html>: --vv-top and --vv-height.
// On an iPhone the keyboard covers the page without resizing it, so 100dvh still reaches under
// the keyboard; the visual viewport is what shrinks. Dialogs on a phone size themselves from
// these (shell.css), so their buttons stay above the keyboard on iOS as on Android.

export function trackVisibleArea(win: Window = window): () => void {
  const vv = win.visualViewport;
  const root = win.document.documentElement;
  const set = () => {
    const top = vv ? vv.offsetTop : 0;
    const height = vv ? vv.height : win.innerHeight;
    root.style.setProperty('--vv-top', `${Math.round(top)}px`);
    root.style.setProperty('--vv-height', `${Math.round(height)}px`);
  };
  set();
  vv?.addEventListener('resize', set);
  vv?.addEventListener('scroll', set);
  win.addEventListener('resize', set);
  return () => {
    vv?.removeEventListener('resize', set);
    vv?.removeEventListener('scroll', set);
    win.removeEventListener('resize', set);
  };
}

/** The lowest y of the screen that shows, in the coordinates of a frame at `frameTop`. */
export function visibleBottomIn(frameTop: number, win: Window = window): number {
  const vv = win.visualViewport;
  return Math.round((vv ? vv.offsetTop + vv.height : win.innerHeight) - frameTop);
}

/**
 * The highest y of the screen that shows, in the same coordinates: an iPhone pans the page up
 * when a text field gains focus, so the top of what shows moves as well as the bottom.
 */
export function visibleTopIn(frameTop: number, win: Window = window): number {
  const vv = win.visualViewport;
  return Math.max(0, Math.round((vv ? vv.offsetTop : 0) - frameTop));
}

/**
 * On an iPhone or iPad only: stop Safari zooming in on a text field smaller than 16 px (and staying
 * zoomed). iOS still lets people pinch-zoom with maximum-scale=1; Android would not, so it is not
 * set there.
 */
export function noFocusZoomOnIos(win: Window = window): void {
  const nav = win.navigator;
  const ios = /iPhone|iPad|iPod/.test(nav.userAgent) || (nav.platform === 'MacIntel' && nav.maxTouchPoints > 1);
  const meta = win.document.querySelector<HTMLMetaElement>('meta[name=viewport]');
  if (!ios || !meta || /maximum-scale/.test(meta.content)) return;
  meta.content += ', maximum-scale=1';
}

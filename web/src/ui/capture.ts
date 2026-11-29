// A picture of the page, for a bug report: the whole of a document (to a height) drawn
// to a JPEG in the browser (html-to-image redraws the page's own elements; nothing asks the
// person for screen-sharing permission). `leaveOut` names elements the picture must not show,
// such as the report panel itself. Framed pages from another machine cannot be drawn and come
// out blank; a framed page on this machine is drawn from its own document (`framedArtifact`).

import { toJpeg } from 'html-to-image';

/** The widest picture sent: a wide screen is scaled down to this. */
const MOST_WIDTH = 1600;
/** The tallest stretch of page drawn: the whole page, up to this. */
const MOST_HEIGHT = 6000;

export async function captureView(doc: Document = document, leaveOut: (el: Element) => boolean = () => false,
  most = Infinity): Promise<string> {
  // a dense page can come out large: drawn again smaller and coarser until it fits, else refused
  for (const [scaleBy, quality] of [[1, 0.78], [0.7, 0.6], [0.5, 0.5]] as const) {
    const url = await draw(doc, leaveOut, scaleBy, quality);
    if (url.length <= most) return url;
  }
  throw new Error('the picture of this page is too large to send');
}

async function draw(doc: Document, leaveOut: (el: Element) => boolean, scaleBy: number, quality: number): Promise<string> {
  const win = doc.defaultView || window;
  // the whole page, not only what shows: the bug button sits at the top, and what is wrong may be
  // further down
  const width = win.innerWidth;
  const height = Math.min(MOST_HEIGHT, Math.max(win.innerHeight, doc.documentElement.scrollHeight, doc.body.scrollHeight));
  const scale = Math.min(1, MOST_WIDTH / Math.max(1, width)) * scaleBy;
  return toJpeg(doc.body, {
    quality,
    width, height,
    canvasWidth: Math.round(width * scale), canvasHeight: Math.round(height * scale), pixelRatio: 1,
    backgroundColor: win.getComputedStyle(doc.body).backgroundColor || '#272e33',
    filter: (node) => !(node instanceof win.Element) || !leaveOut(node),
    skipFonts: true,
  });
}

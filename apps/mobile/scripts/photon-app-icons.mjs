// GENERATED from @photon/ui by scripts/app-icons.mjs. Do not edit here: change photon-ui, then re-run it. photon-ui 8261478d2571
// The Photon apps' icon family (DESIGN.md, "App icons"): ONE drawing for every app's launcher icon.
//
// Every icon is the same dark tile and the same yellow ring at the same size. Each app adds its own sign in front of the ring, in the text
// color, with a thin gap of tile around it. The suite app (Photon) is the ring alone. Apps are told apart by the sign's shape, never by color.
// A new app adds one line to APPS (and its sign to SIGNS); nobody draws an icon by hand.
//
// Self-contained on purpose (no imports, no file reads): it runs in Node and in a browser, and a product that cannot depend on @photon/ui
// keeps a copy (node scripts/app-icons.mjs --copy-to <dir>). The numbers below repeat src/tokens.css and assets/favicon.svg;
// test/app-icons.test.js fails when they drift apart.
//
// Everything is SVG on Android's adaptive-icon canvas: 108 units, of which a launcher shows the middle 72 at most (the tile) and, on every
// device, at least the middle circle of radius 33 (the safe zone). Other platforms use the same picture: tile() is the middle 72.

/** The tile: --bg. */
export const TILE = "#0f1115";
/** The ring: --brand. */
export const RING_COLOR = "#f6e55a";
/** The sign: --text. */
export const SIGN_COLOR = "#e6e8eb";

/** The ring as assets/favicon.svg has it: a square `side` units across with rounded corners, the ring centered in it. */
export const RING = { side: 64, rx: 24, ry: 8.5, tilt: -18, stroke: 5.5, corner: 14 };

export const CANVAS = 108;
export const VISIBLE = 72;
export const SAFE_RADIUS = 33;
/** Side of a sign's 24-unit box on the canvas (its drawn shape is about three quarters of that). */
export const SIGN_BOX = 31;
/** The gap of tile between a sign and the ring behind it. */
export const SIGN_GAP = 2.6;

// Material Design Icons (Pictogrammers, Apache-2.0; see NOTICE), unmodified from @mdi/js 7.4.47. Signs are the FILLED variants: a sign must
// read at 24 px and as a one-color silhouette, where an outline falls apart. (Icons inside a page stay outline: shell/icons.tsx.)
// Only tile shows inside a sign: the ring is cut out by the sign's silhouette plus the gap. A sign with an inside the ring would show
// through (the headset's band) also gives `cut`, Photon's own path: the sign's outline with that inside closed. It is never painted.
export const SIGNS = {
  phone: { mdi: "mdiPhone", d: "M6.62,10.79C8.06,13.62 10.38,15.94 13.21,17.38L15.41,15.18C15.69,14.9 16.08,14.82 16.43,14.93C17.55,15.3 18.75,15.5 20,15.5A1,1 0 0,1 21,16.5V20A1,1 0 0,1 20,21A17,17 0 0,1 3,4A1,1 0 0,1 4,3H7.5A1,1 0 0,1 8.5,4C8.5,5.25 8.7,6.45 9.07,7.57C9.18,7.92 9.1,8.31 8.82,8.59L6.62,10.79Z" },
  headset: {
    mdi: "mdiHeadset",
    d: "M12,1C7,1 3,5 3,10V17A3,3 0 0,0 6,20H9V12H5V10A7,7 0 0,1 12,3A7,7 0 0,1 19,10V12H15V20H19V21H12V23H18A3,3 0 0,0 21,20V10C21,5 16.97,1 12,1Z",
    // d's outer edge; from the left earcup's foot straight across to the mic boom instead of up around the inside of the band
    cut: "M12,1C7,1 3,5 3,10V17A3,3 0 0,0 6,20H12V23H18A3,3 0 0,0 21,20V10C21,5 16.97,1 12,1Z",
  },
};

/** The apps. `sign: null` is the suite app: the ring alone. Exactly one app has no sign, and no two share one. */
export const APPS = {
  photon: { name: "Photon", sign: null },
  vox: { name: "PhotonVox", sign: "phone" },
  comms: { name: "PhotonComms", sign: "headset" },
};

const C = CANVAS / 2;
const U = VISIBLE / RING.side; // favicon units to canvas units: the favicon's square is the tile
const n = (x) => +x.toFixed(4);

function app(id) {
  const a = APPS[id];
  if (!a) throw new Error(`no app "${id}" in the icon family (app-icons/family.mjs)`);
  return a;
}

const ring = (color) =>
  `<ellipse rx="${n(RING.rx * U)}" ry="${n(RING.ry * U)}" transform="translate(${C} ${C}) rotate(${RING.tilt})" fill="none" stroke="${color}" stroke-width="${n(RING.stroke * U)}"/>`;

/**
 * An app's foreground: SVG shapes on the 108-unit canvas, nothing behind them. The sign's silhouette (its `cut`, else the sign itself)
 * and the gap around it are cut out of the ring (a mask), not painted, so the same shapes work on any ground. With `color`, every shape
 * is drawn in that one color: Android 13's themed (monochrome) layer, or a silhouette. Draw it once per document for each app: the
 * mask's id is the app's.
 */
export function foreground(id, { color } = {}) {
  const { sign } = app(id);
  if (!sign) return ring(color ?? RING_COLOR);
  const { d, cut = d } = SIGNS[sign];
  const s = SIGN_BOX / 24;
  const place = `transform="translate(${n(C - SIGN_BOX / 2)} ${n(C - SIGN_BOX / 2)}) scale(${n(s)})"`;
  const mask = `photon-app-icon-gap-${id}`;
  return (
    `<mask id="${mask}" maskUnits="userSpaceOnUse" x="0" y="0" width="${CANVAS}" height="${CANVAS}"><rect width="${CANVAS}" height="${CANVAS}" fill="#fff"/>` +
    `<path ${place} d="${cut}" fill="#000" stroke="#000" stroke-width="${n((2 * SIGN_GAP) / s)}" stroke-linejoin="round"/></mask>` +
    `<g mask="url(#${mask})">${ring(color ?? RING_COLOR)}</g>` +
    `<path ${place} d="${d}" fill="${color ?? SIGN_COLOR}"/>`
  );
}

/** The whole 108-unit layer as an <svg>, transparent: the adaptive icon's foreground, or with `color` its one-color layer. */
export function layer(id, { color, size = CANVAS } = {}) {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 ${CANVAS} ${CANVAS}">${foreground(id, { color })}</svg>`;
}

/**
 * The icon on its tile as an <svg>: what a launcher shows, and the icon everywhere there are no layers (iOS, desktop, the web, the
 * legacy Android PNGs). `corner` is the tile's corner radius as a part of its side: the favicon's by default, 0 for a platform that
 * masks the icon itself (iOS), 0.5 for a circle. `inset` leaves that part of the picture empty on each side (desktop icons).
 */
export function tile(id, { size = RING.side, corner = RING.corner / RING.side, inset = 0 } = {}) {
  if (!(corner >= 0 && corner <= 0.5)) throw new Error("corner is a part of the side, 0 to 0.5");
  if (!(inset >= 0 && inset < 0.5)) throw new Error("inset is a part of the picture's side, 0 to 0.5");
  const o = (CANVAS - VISIBLE) / 2;
  const view = VISIBLE / (1 - 2 * inset);
  const from = n(C - view / 2);
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="${from} ${from} ${n(view)} ${n(view)}" role="img" aria-label="${app(id).name}">` +
    `<rect x="${o}" y="${o}" width="${VISIBLE}" height="${VISIBLE}" rx="${n(corner * VISIBLE)}" fill="${TILE}"/>${foreground(id)}</svg>`
  );
}

/** How far the foreground reaches from the center of the canvas, at most: it must stay inside SAFE_RADIUS. */
export function reach(id) {
  const ringReach = (RING.rx + RING.stroke / 2) * U;
  return app(id).sign ? Math.max(ringReach, Math.hypot(SIGN_BOX / 2, SIGN_BOX / 2)) : ringReach;
}

/* Where each open card sits beside the column (5 December 2026).
 *
 * The ask: a side is not one slot. A short card leaves the side mostly empty, so
 * the next card on that side opens in the room under it instead of taking its
 * place. A side with no room left sends the card to the other side; with no room
 * on either, the cards on its side share the height. A card is never squeezed so
 * small that it cannot be read - the one used longest ago folds to its title bar
 * instead, one press from open again. And a reviewer can pick up any card by its
 * title and put it on the other side, or higher or lower on its own.
 *
 * This file is only the arithmetic, so it can be read on its own: given the open
 * cards in order, the room on each side and how tall each card would like to be,
 * where each one goes. Desk.tsx measures and draws.
 */

import type { PanelKey, Side } from "./deskKit";

/* One open card, and the side it is on. Cards on a side stack top to bottom in
   the order of the list. */
export interface Placed {
  key: PanelKey;
  side: Side;
}

/* A rectangle, measured from the top left of the desk. */
export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Spot extends Box {
  folded: boolean;
}

/* How tall a card is: its title bar alone, and the whole of it with nothing cut. */
export interface Size {
  head: number;
  full: number;
}

/* Between two cards on a side. */
export const GAP = 12;

/* A card is not made shorter than this to make room (or than itself, if it is
   shorter): below it, a card shows a few lines and a scroll bar, which is not
   reading. */
export const SQUEEZE_TO = 200;

/* The free height a side needs below its cards to take another one. */
export const ROOM_FOR_ONE = 200;

/* As wide as a card gets with a side on each hand of the column: 35rem. With one
   side only, a card takes all of it. */
export const WIDEST = 560;

/* Each card its own height where there is room for it, the rest shared evenly
   among the cards that want more: the shortest are given what they ask for
   first, and what is left is split among the others. */
export function shares(wants: number[], room: number): number[] {
  const order = wants.map((_, index) => index).sort((a, b) => wants[a] - wants[b]);
  const given = wants.map(() => 0);
  let left = Math.max(room, 0);
  let count = wants.length;
  for (const index of order) {
    const fair = left / count;
    given[index] = Math.min(Math.max(wants[index], 0), fair);
    left -= given[index];
    count -= 1;
  }
  return given;
}

/* The cards on one side, top to bottom. `recency` is higher for a card used more
   lately; the most recent card is never the one folded. */
function laneSpots(
  keys: PanelKey[],
  side: Side,
  lane: Box,
  size: (key: PanelKey) => Size,
  recency: (key: PanelKey) => number,
  widest: number,
  spots: Map<PanelKey, Spot>,
): number {
  if (keys.length === 0) return lane.h;

  const gaps = GAP * (keys.length - 1);
  const folded = new Set<PanelKey>();
  let heights: number[] = [];
  for (;;) {
    const open = keys.filter((key) => !folded.has(key));
    const bars = keys.filter((key) => folded.has(key)).reduce((sum, key) => sum + size(key).head, 0);
    const wants = open.map((key) => Math.min(size(key).full, lane.h));
    const given = shares(wants, lane.h - gaps - bars);
    const squeezed = open.some((_, index) => given[index] < Math.min(wants[index], SQUEEZE_TO) - 0.5);
    heights = keys.map((key) => (folded.has(key) ? size(key).head : given[open.indexOf(key)]));
    if (!squeezed || open.length <= 1) break;
    const oldest = open.reduce((prior, key) => (recency(key) < recency(prior) ? key : prior));
    folded.add(oldest);
  }

  const width = Math.min(lane.w, widest);
  /* Next to the column: a card on the left lines up with the column's left edge. */
  const x = side === "left" ? lane.x + lane.w - width : lane.x;
  let y = lane.y;
  keys.forEach((key, index) => {
    spots.set(key, { x, y, w: width, h: heights[index], folded: folded.has(key) });
    y += heights[index] + GAP;
  });
  const used = heights.reduce((sum, height) => sum + height, 0) + gaps;
  return lane.h - used;
}

/* Every open card's spot, and the height left free under the cards on each side. */
export function arrange(
  placed: Placed[],
  lanes: Record<Side, Box>,
  size: (key: PanelKey) => Size,
  recency: (key: PanelKey) => number,
  widest: number,
): { spots: Map<PanelKey, Spot>; free: Record<Side, number> } {
  const spots = new Map<PanelKey, Spot>();
  const free = {
    left: laneSpots(keysOn(placed, "left"), "left", lanes.left, size, recency, widest, spots),
    right: laneSpots(keysOn(placed, "right"), "right", lanes.right, size, recency, widest, spots),
  };
  return { spots, free };
}

export function keysOn(placed: Placed[], side: Side): PanelKey[] {
  return placed.filter((item) => item.side === side).map((item) => item.key);
}

/* The order with one card taken out and put back on `side`, `index` cards from
   the top of that side. */
export function moved(placed: Placed[], key: PanelKey, side: Side, index: number): Placed[] {
  const rest = placed.filter((item) => item.key !== key);
  const onSide = rest.filter((item) => item.side === side);
  const item: Placed = { key, side };
  if (index >= onSide.length) {
    const last = onSide.at(-1);
    if (!last) return [...rest, item];
    const after = rest.indexOf(last) + 1;
    return [...rest.slice(0, after), item, ...rest.slice(after)];
  }
  const before = rest.indexOf(onSide[Math.max(index, 0)]);
  return [...rest.slice(0, before), item, ...rest.slice(before)];
}

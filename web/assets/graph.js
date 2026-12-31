// The plan as a drawing: one box for each piece, and arrows from what is built first to what needs it.
// The arrows come from the server. This file only decides where the boxes and the lines go.
import { h, s } from "./dom.js";
import { COLORS } from "./steps.js";

const WIDTH = 176, HEIGHT = 88; // One box.
const GAP = 36, SIDE = 24; // Between two boxes, and left and right of them.
const MOST = 3; // Boxes next to each other.
const LANE = 10; // Between two lines that run side by side.

/** Each service has one colour, in the order they come up in the plan. */
export function colorsOf(pieces) {
  const services = [...new Set(pieces.map((p) => p.service))];
  return pieces.map((p) => COLORS[services.indexOf(p.service) % COLORS.length]);
}

/** The pieces in the order they are built, each with its place in the plan. */
export const inOrder = (pieces) => pieces.map((piece, at) => ({ piece, at })).sort((a, b) => (a.piece.turn ?? a.at) - (b.piece.turn ?? b.at));

export function costMark(piece) {
  if (piece.removes) return "gets removed";
  return { free: "usually $0", low: "usually $0", paid: "can cost money" }[piece.cost] || "cost not known";
}

// ---- where the boxes go ----

/** Rows of ids. A piece is always lower than all it needs. Pieces with arrows go first, so an arrow stays short. */
function rowsOf(pieces) {
  const behind = new Map();
  const depth = (id) => {
    if (!behind.has(id)) behind.set(id, 1 + Math.max(0, ...pieces.filter((p) => p.needs.includes(id)).map((p) => depth(p.id))));
    return behind.get(id);
  };
  // First what is waiting on a piece above, then what others wait for, and last what stands alone.
  const rank = (p) => (p.needs.length ? 100 : 0) + depth(p.id);
  const rows = [], placed = new Set();
  while (placed.size < pieces.length) {
    const open = pieces.filter((p) => !placed.has(p.id) && p.needs.every((need) => placed.has(need)));
    const row = open.sort((a, b) => rank(b) - rank(a)).slice(0, MOST).map((p) => p.id);
    if (!row.length) break; // A circle. The server never sends one.
    row.forEach((id) => placed.add(id));
    rows.push(row.sort((a, b) => pieces.findIndex((p) => p.id === a) - pieces.findIndex((p) => p.id === b)));
  }
  return rows;
}

/** Every way to put `ids` in `count` columns. */
function* ways(ids, count, taken = []) {
  if (taken.length === ids.length) yield taken;
  else for (let c = 0; c < count; c += 1) if (!taken.includes(c)) yield* ways(ids, count, [...taken, c]);
}

/** The column of each piece: as close as it can be to what it needs and to what needs it. */
function columnsOf(rows, pieces, count) {
  const col = new Map(rows.flatMap((row) => row.map((id, i) => [id, i])));
  const near = new Map(pieces.map((p) => [p.id, [...p.needs]]));
  pieces.forEach((p) => p.needs.forEach((need) => near.get(need).push(p.id)));
  const seen = new Set();
  for (let round = 0; round < 4; round += 1) {
    for (const row of rows) {
      let best = null;
      for (const way of ways(row, count)) {
        const far = way.reduce((sum, c, i) => sum + near.get(row[i]).filter((id) => round || seen.has(id)).reduce((d, id) => d + Math.abs(c - col.get(id)), 0) + (i && way[i - 1] > c ? 0.1 : 0) + c / 100, 0);
        if (!best || far < best.far) best = { far, way };
      }
      row.forEach((id, i) => { col.set(id, best.way[i]); seen.add(id); });
    }
  }
  return col;
}

// ---- where the lines go ----

const upright = (points) => points.slice(1).map(([x, y], i) => [points[i][0], points[i][1], x, y]).filter(([x1, , x2]) => x1 === x2).map(([x, a, , b]) => [x, Math.min(a, b), Math.max(a, b)]);

/** How often this line would lie on, or right next to, another one that has nothing to do with it. */
function clashes(line, others) {
  let count = 0;
  for (const other of others) {
    const related = other.from === line.from || other.to === line.to;
    for (const [x, a, b] of upright(line.points)) {
      for (const [ox, oa, ob] of upright(other.points)) {
        if (Math.abs(x - ox) < 5 && !(related && x === ox) && Math.min(b, ob) - Math.max(a, oa) > 1) count += 1;
      }
    }
  }
  return count;
}

/** Without the points in the middle of a straight line. */
const tidy = (points) => points.filter(([x, y], i) => {
  const [px, py] = points[i - 1] || [], [nx, ny] = points[i + 1] || [];
  return !((x === px && y === py) || (x === px && x === nx) || (y === py && y === ny));
});
const longWay = (points) => points.slice(1).reduce((sum, [x], i) => sum + Math.abs(x - points[i][0]), 0) + 20 * points.length;

export function layout(given) {
  const known = new Set(given.map((p) => p.id));
  const pieces = given.map((p) => ({ id: p.id, needs: (p.needs || []).filter((id) => known.has(id)) }));
  const rows = rowsOf(pieces);
  const count = Math.max(0, ...rows.map((row) => row.length));
  const col = columnsOf(rows, pieces, count);
  const rowOf = new Map(rows.flatMap((row, r) => row.map((id) => [id, r])));
  const left = (c) => SIDE + c * (WIDTH + GAP);
  const middle = (id) => left(col.get(id)) + WIDTH / 2;

  const edges = pieces.flatMap((p) => p.needs.map((need) => ({ from: need, to: p.id })));
  // Below each row every piece with an arrow has a lane of its own, so two arrows never share one.
  const lanes = rows.map(() => []);
  for (const { from, to } of edges) {
    for (const r of new Set([rowOf.get(from), rowOf.get(to) - 1])) if (!lanes[r].includes(from)) lanes[r].push(from);
  }
  lanes.forEach((lane) => lane.sort((a, b) => col.get(a) - col.get(b) || rowOf.get(a) - rowOf.get(b)));
  const top = [4];
  lanes.forEach((lane, r) => top.push(top[r] + HEIGHT + (lane.length ? 42 + LANE * (lane.length - 1) : 24)));
  const laneY = (r, id) => top[r] + HEIGHT + 14 + LANE * lanes[r].indexOf(id);

  const drawn = [];
  const taken = (c, from, to) => rows.slice(from + 1, to).some((row) => row.some((id) => col.get(id) === c));
  const between = Array.from({ length: count + 1 }, (_, c) => (c === 0 ? SIDE / 2 : c === count ? left(count) - GAP + SIDE / 2 : left(c) - GAP / 2));

  /** All the ways this arrow can go, when it comes in `off` the middle of its box. */
  function* paths({ from, to }, off) {
    const a = rowOf.get(from), b = rowOf.get(to);
    const x = middle(from), end = middle(to) + off, tip = top[b] - 3;
    const first = laneY(a, from), last = laneY(b - 1, from);
    const start = [x, top[a] + HEIGHT];
    if (b === a + 1) {
      yield [start, [x, first], [end, first], [end, tip]];
      return;
    }
    const down = [];
    if (!taken(col.get(to), a, b)) down.push(end);
    for (let c = 0; c < count; c += 1) if (!taken(c, a, b)) down.push(left(c) + WIDTH / 2, left(c) + WIDTH / 2 + 24, left(c) + WIDTH / 2 - 24);
    between.forEach((at) => down.push(at, at - 6, at + 6, at - 11, at + 11));
    for (const at of down) yield [start, [x, first], [at, first], [at, last], [end, last], [end, tip]];
  }

  /** Draws all the arrows into one box. They come in at the same point. */
  function into(id) {
    const mine = edges.filter((e) => e.to === id);
    const others = drawn.filter((line) => line.to !== id);
    let best = null;
    for (const off of [0, 24, -24, 48, -48, 66, -66]) {
      const lines = [];
      let price = Math.abs(off);
      for (const edge of mine) {
        let pick = null;
        for (const way of paths(edge, off)) {
          const line = { ...edge, points: tidy(way) };
          const cost = longWay(line.points) + 5000 * clashes(line, [...others, ...lines]);
          if (!pick || cost < pick.cost) pick = { cost, line };
        }
        lines.push(pick.line);
        price += pick.cost;
      }
      if (!best || price < best.price) best = { price, lines };
    }
    drawn.splice(0, drawn.length, ...others, ...best.lines);
  }
  const waiting = rows.flat().filter((id) => edges.some((e) => e.to === id));
  for (let round = 0; round < 3; round += 1) waiting.forEach(into);

  return {
    width: count ? left(count) - GAP + SIDE : 0,
    height: top[rows.length] - (rows.length ? 20 : 0),
    nodeWidth: WIDTH, nodeHeight: HEIGHT,
    nodes: pieces.map(({ id }) => ({ id, x: left(col.get(id)), y: top[rowOf.get(id)] })),
    lines: drawn,
  };
}

/** The line with round corners. */
function pathOf(points) {
  let d = `M${points[0]}`;
  for (let i = 1; i < points.length - 1; i += 1) {
    const [[ax, ay], [x, y], [bx, by]] = points.slice(i - 1, i + 2);
    const r = Math.min(9, (Math.abs(x - ax) + Math.abs(y - ay)) / 2, (Math.abs(bx - x) + Math.abs(by - y)) / 2);
    d += `L${x - Math.sign(x - ax) * r} ${y - Math.sign(y - ay) * r}Q${x} ${y} ${x + Math.sign(bx - x) * r} ${y + Math.sign(by - y) * r}`;
  }
  return `${d}L${points[points.length - 1]}`;
}

// ---- drawing ----

// State: [look, sign, words]. The look is a class in style.css. "" is a plan.
const LOOKS = {
  waiting: ["", "", "Waiting"], building: ["now", "", "Building…"],
  ready: ["done", "✓", "Ready"], built: ["done", "✓", "Was built"], kept: ["done", "✓", "Already there"],
  practice: ["", "", "Practice run"], approval: ["off", "", "Needs your yes"], asked: ["now", "", "Not finished yet"],
  failed: ["bad", "✕", "Didn't work"], partly: ["bad", "!", "Partly set up"], unsure: ["ask", "?", "Not sure"], unknown: ["ask", "?", "Not sure"],
  blocked: ["off", "–", "Skipped"], skipped: ["off", "–", "Not started"],
  removed: ["gone", "", "Removed"], gone: ["gone", "", "Already gone"],
};

/**
 * The drawing. `states` has one word for each piece, or is null for a plan. `fresh(i)` says that this piece
 * just landed. Screen readers get the list next to it instead.
 */
export function graph(pieces, states = null, fresh = () => false) {
  const map = layout(pieces);
  const colors = colorsOf(pieces);
  const gone = new Set(pieces.filter((_, i) => ["removed", "gone"].includes(states?.[i])).map((p) => p.id));
  const ink = (ids) => (ids.some((id) => gone.has(id)) ? "#c4ccdb" : "#46516b");
  const tips = new Map(map.lines.map((line) => [line.to, line.points[line.points.length - 1]]));
  return h("div", { class: "dag", "aria-hidden": "true" }, h("div", { class: "dag-in", style: `width: ${map.width}px; height: ${map.height}px` },
    s("svg", { width: map.width, height: map.height },
      s("g", { fill: "none", "stroke-width": 2.5 }, map.lines.map((line) => s("path", { d: pathOf(line.points), stroke: ink([line.from, line.to]), "data-edge": `${line.from}>${line.to}` }))),
      s("g", null, [...tips].map(([id, [x, y]]) => s("path", { d: `M${x - 7} ${y - 8}h14l-7 11z`, fill: ink([id]) })))),
    pieces.map((p, i) => {
      const [look, sign, words] = states ? LOOKS[states[i]] || ["", "", ""] : ["", "", costMark(p)];
      return h("div", {
        class: `node ${look}${look === "now" && states[i] === "building" ? " busy" : ""}${fresh(i) ? " blk" : ""}`, "data-id": p.id, title: [p.label, p.name].filter(Boolean).join(": "),
        style: `left: ${map.nodes[i].x}px; top: ${map.nodes[i].y}px; width: ${map.nodeWidth}px; height: ${map.nodeHeight}px; --c: ${colors[i]}`,
      }, sign && h("i", null, sign), h("b", null, p.label), p.name && h("span", null, p.name), h("em", { class: !states && p.cost === "paid" ? "paid" : null }, words));
    })));
}

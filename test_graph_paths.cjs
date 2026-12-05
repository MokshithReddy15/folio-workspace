const assert = require('node:assert/strict');
global.window = {};
require('./static/graph.js');
const trace = window.shortestConnection;
const edges = [{aId:'A',bId:'B',evidence:12},{aId:'C',bId:'B',evidence:14},{aId:'C',bId:'A',evidence:15}];
assert.deepEqual(trace(edges,'A','C'),[edges[2]]);
assert.deepEqual(trace(edges.slice(0,2),'A','C'),edges.slice(0,2));
assert.deepEqual(trace(edges,'C','C'),[]);
assert.equal(trace(edges,'A','missing'),null);

// Verify explicit course_key/unit_key/parent_id layout without solid-edge propagation guessing
const graphLayout = window.graphLayout;
const nodeMap = new Map([
  ['unit:os:1', { id: 'unit:os:1', type: 'unit', label: 'OS Unit 1', course_key: 'os', unit_key: 'unit:os:1', unit_number: 1, parent_id: 'course:os' }],
  ['unit:dsa:1', { id: 'unit:dsa:1', type: 'unit', label: 'DSA Unit 1', course_key: 'dsa', unit_key: 'unit:dsa:1', unit_number: 1, parent_id: 'course:dsa' }],
  ['paper:dsa:2026', { id: 'paper:dsa:2026', type: 'pyq_paper', label: 'May 2026 DSA', course_key: 'dsa', unit_number: 2, parent_id: 'unit:dsa:2' }],
  ['q:dsa:23a', { id: 'q:dsa:23a', type: 'pyq_question', label: 'Q23(a)', course_key: 'dsa', parent_id: 'paper:dsa:2026' }],
]);
const mixedEdges = [
  { aId: 'q:dsa:23a', bId: 'unit:os:1', rel: 'tests_topic', style: 'solid' },
  { aId: 'q:dsa:23a', bId: 'paper:dsa:2026', rel: 'in_paper', style: 'solid' },
];
const pts = graphLayout(['unit:os:1', 'unit:dsa:1', 'paper:dsa:2026', 'q:dsa:23a'], mixedEdges, nodeMap);
assert.notEqual(
  Math.hypot(pts.get('unit:os:1').x - pts.get('unit:dsa:1').x, pts.get('unit:os:1').y - pts.get('unit:dsa:1').y),
  0,
  'Two courses with Unit 1 must occupy distinct layout sectors'
);
assert.ok(pts.get('q:dsa:23a').x !== undefined && pts.get('q:dsa:23a').y !== undefined);

// Verify idle RAF stops scheduling frames once settled
const noop = () => {};
function makeEl(tag) {
  const el = {
    tagName: String(tag || 'DIV').toUpperCase(),
    className: '',
    innerHTML: '',
    textContent: '',
    value: '',
    hidden: false,
    disabled: false,
    open: false,
    dataset: {},
    style: {},
    options: [],
    isConnected: true,
    classList: { toggle: noop, add: noop, remove: noop },
    add(opt) { this.options.push(opt); },
    replaceChildren(...args) { this.options = [...args]; },
    append() {},
    addEventListener: noop,
    setAttribute: noop,
    setPointerCapture: noop,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 800, height: 500 }),
    getContext: () => ({
      setTransform: noop, clearRect: noop, save: noop, restore: noop, translate: noop, scale: noop,
      beginPath: noop, moveTo: noop, lineTo: noop, closePath: noop, stroke: noop, fill: noop, arc: noop, arcTo: noop,
      setLineDash: noop, quadraticCurveTo: noop, fillText: noop, measureText: s => ({ width: String(s).length * 6 }),
    }),
    querySelector: sel => makeEl(sel),
    querySelectorAll: () => [],
  };
  return el;
}
const rootEl = makeEl('div');
const bySel = new Map();
rootEl.querySelector = sel => {
  if (!bySel.has(sel)) bySel.set(sel, makeEl(sel));
  return bySel.get(sel);
};
global.document = {
  documentElement: { getAttribute: () => 'dark' },
  hidden: false,
  createElement: tag => makeEl(tag),
  addEventListener: noop,
  removeEventListener: noop,
};
global.Option = function(text, value) { return { text, value }; };
global.ResizeObserver = undefined;

let rafQueue = [];
let nextRafId = 1;
let simNow = 1000;
global.performance = { now: () => simNow };
global.requestAnimationFrame = cb => {
  const id = nextRafId++;
  rafQueue.push({ id, cb });
  return id;
};
global.cancelAnimationFrame = id => {
  rafQueue = rafQueue.filter(item => item.id !== id);
};

const dispose = window.mountGraph(
  rootEl,
  {
    nodes: [
      { node_id: 'course:dsa', label: 'DSA', node_type: 'course_handout', is_center: true, course_key: 'dsa' },
      { node_id: 'unit:dsa:1', label: 'Unit 1: DP', node_type: 'unit', unit_number: 1, course_key: 'dsa', unit_key: 'unit:dsa:1' },
    ],
    edges: [
      { src_id: 'course:dsa', dst_id: 'unit:dsa:1', a: 'DSA', b: 'Unit 1: DP', a_type: 'course_handout', b_type: 'unit', rel: 'has_unit' },
    ],
  },
  noop,
  null,
  () => true,
  null,
  {}
);

for (let i = 0; i < 400 && rafQueue.length > 0; i++) {
  const batch = rafQueue.splice(0, rafQueue.length);
  simNow += 32;
  for (const job of batch) job.cb(simNow);
}
assert.equal(rafQueue.length, 0, 'Idle graph must stop scheduling requestAnimationFrame once settled');
assert.equal(window.__folioGraphLoopStats.rafActive, false);

// Verify keyboard navigation selects nodes and zooms without errors
const canvasEl = bySel.get('.graph-canvas');
assert.equal(typeof canvasEl.onkeydown, 'function', 'Canvas keyboard navigation handler must be attached');
let prevented = false;
canvasEl.onkeydown({ key: 'ArrowRight', preventDefault: () => { prevented = true; } });
assert.equal(prevented, true);
assert.ok(rafQueue.length > 0, 'Keyboard node navigation must schedule redraw frames');
for (let i = 0; i < 400 && rafQueue.length > 0; i++) {
  const batch = rafQueue.splice(0, rafQueue.length);
  simNow += 32;
  for (const job of batch) job.cb(simNow);
}
assert.equal(window.__folioGraphLoopStats.rafActive, false);
canvasEl.onkeydown({ key: 'Escape', preventDefault: () => {} });
dispose();

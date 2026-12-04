const assert = require('node:assert/strict');
global.window = {};
require('./static/graph.js');
const trace = window.shortestConnection;
const edges = [{aId:'A',bId:'B',evidence:12},{aId:'C',bId:'B',evidence:14},{aId:'C',bId:'A',evidence:15}];
assert.deepEqual(trace(edges,'A','C'),[edges[2]]);
assert.deepEqual(trace(edges.slice(0,2),'A','C'),edges.slice(0,2));
assert.deepEqual(trace(edges,'C','C'),[]);
assert.equal(trace(edges,'A','missing'),null);

const assert = require('node:assert/strict');
global.window = {};
require('./static/markdown_math.js');
const {renderPassage,renderRichAnswer} = window.FolioMarkdownMath;
const source = String.raw`The result is \(y=\frac{x^{2}}{\sqrt{2}}\).`;
for (const render of [renderPassage,renderRichAnswer]) {
  const html = render(source);
  for (const token of ['math-frac-num','math-frac-den','math-sup','math-sqrt','role="math"']) assert.ok(html.includes(token),token);
}
assert.ok(renderPassage('<b>OCR</b>').includes('&lt;b&gt;'));
assert.equal(renderPassage('Price $50 and $100'),'Price $50 and $100');
assert.ok(!renderPassage('`\\(x^2\\)`').includes('role="math"'));

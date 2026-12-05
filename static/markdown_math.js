/* Offline, CSP-safe (no inline scripts/CDN) Markdown + Fenced Code + LaTeX Math Renderer */
(function (global) {
  'use strict';

  function escHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  var GREEK_AND_SYMBOLS = {
    '\\alpha': 'α', '\\beta': 'β', '\\gamma': 'γ', '\\delta': 'δ', '\\epsilon': 'ε',
    '\\varepsilon': 'ε', '\\zeta': 'ζ', '\\eta': 'η', '\\theta': 'θ', '\\vartheta': 'ϑ',
    '\\iota': 'ι', '\\kappa': 'κ', '\\lambda': 'λ', '\\mu': 'μ', '\\nu': 'ν',
    '\\xi': 'ξ', '\\pi': 'π', '\\varpi': 'ϖ', '\\rho': 'ρ', '\\sigma': 'σ',
    '\\varsigma': 'ς', '\\tau': 'τ', '\\upsilon': 'υ', '\\phi': 'φ', '\\varphi': 'ϕ',
    '\\chi': 'χ', '\\psi': 'ψ', '\\omega': 'ω',
    '\\Gamma': 'Γ', '\\Delta': 'Δ', '\\Theta': 'Θ', '\\Lambda': 'Λ', '\\Xi': 'Ξ',
    '\\Pi': 'Π', '\\Sigma': 'Σ', '\\Upsilon': 'Υ', '\\Phi': 'Φ', '\\Psi': 'Ψ', '\\Omega': 'Ω',
    '\\infty': '∞', '\\partial': '∂', '\\nabla': '∇', '\\sum': '∑', '\\prod': '∏',
    '\\int': '∫', '\\iint': '∬', '\\oint': '∮',
    '\\leq': '≤', '\\le': '≤', '\\geq': '≥', '\\ge': '≥', '\\neq': '≠', '\\ne': '≠',
    '\\approx': '≈', '\\equiv': '≡', '\\sim': '∼', '\\propto': '∝', '\\pm': '±', '\\mp': '∓',
    '\\times': '×', '\\cdot': '·', '\\div': '÷', '\\ast': '∗', '\\star': '⋆',
    '\\rightarrow': '→', '\\to': '→', '\\leftarrow': '←', '\\leftrightarrow': '↔',
    '\\Rightarrow': '⇒', '\\Leftarrow': '⇐', '\\Leftrightarrow': '⇔', '\\iff': '⇔',
    '\\implies': '⇒', '\\mapsto': '↦',
    '\\forall': '∀', '\\exists': '∃', '\\nexists': '∄', '\\in': '∈', '\\notin': '∉',
    '\\subset': '⊂', '\\subseteq': '⊆', '\\supset': '⊃', '\\supseteq': '⊇',
    '\\cup': '∪', '\\cap': '∩', '\\emptyset': '∅', '\\varnothing': '∅',
    '\\land': '∧', '\\lor': '∨', '\\neg': '¬', '\\lnot': '¬',
    '\\degree': '°', '\\circ': '∘', '\\angle': '∠', '\\perp': '⊥', '\\parallel': '∥',
    '\\therefore': '∴', '\\because': '∵', '\\dots': '…', '\\ldots': '…', '\\cdots': '⋯',
    '\\mathbb{R}': 'ℝ', '\\mathbb{N}': 'ℕ', '\\mathbb{Z}': 'ℤ', '\\mathbb{Q}': 'ℚ', '\\mathbb{C}': 'ℂ',
    '\\%': '%', '\\{': '{', '\\}': '}'
  };

  function findMatchingBrace(str, openIdx) {
    if (str[openIdx] !== '{') return -1;
    var depth = 0;
    for (var i = openIdx; i < str.length; i++) {
      if (str[i] === '\\') { i++; continue; }
      if (str[i] === '{') depth++;
      else if (str[i] === '}') {
        depth--;
        if (depth === 0) return i;
      }
    }
    return -1;
  }

  function renderLatexInner(tex) {
    var src = String(tex || '').trim();
    var out = '';
    var i = 0;

    function readGroupOrAtom(pos) {
      while (pos < src.length && src[pos] === ' ') pos++;
      if (pos >= src.length) return { content: '', next: pos };
      if (src[pos] === '{') {
        var end = findMatchingBrace(src, pos);
        if (end !== -1) {
          return { content: src.slice(pos + 1, end), next: end + 1 };
        }
      }
      if (src[pos] === '\\') {
        var m = src.slice(pos).match(/^\\[A-Za-z]+/);
        if (m) return { content: m[0], next: pos + m[0].length };
      }
      return { content: src[pos], next: pos + 1 };
    }

    while (i < src.length) {
      var ch = src[i];

      if (ch === '\\') {
        // \frac{num}{den}
        if (src.startsWith('\\frac', i) || src.startsWith('\\dfrac', i) || src.startsWith('\\tfrac', i)) {
          var cmdLen = src.startsWith('\\frac', i) ? 5 : 6;
          if (!/[A-Za-z]/.test(src[i + cmdLen] || '')) {
            var numG = readGroupOrAtom(i + cmdLen);
            var denG = readGroupOrAtom(numG.next);
            out += '<span class="math-frac"><span class="math-frac-num">' + renderLatexInner(numG.content) + '</span>' +
              '<span class="math-frac-den">' + renderLatexInner(denG.content) + '</span></span>';
            i = denG.next;
            continue;
          }
        }
        // \sqrt[n]{x} or \sqrt{x}
        if (src.startsWith('\\sqrt', i) && !/[A-Za-z]/.test(src[i + 5] || '')) {
          var p = i + 5;
          var rootIndex = '';
          while (p < src.length && src[p] === ' ') p++;
          if (src[p] === '[') {
            var closeBr = src.indexOf(']', p + 1);
            if (closeBr !== -1) {
              rootIndex = '<sup class="math-root-idx">' + renderLatexInner(src.slice(p + 1, closeBr)) + '</sup>';
              p = closeBr + 1;
            }
          }
          var radG = readGroupOrAtom(p);
          out += '<span class="math-sqrt">' + rootIndex + '<span class="math-sqrt-sign">√</span><span class="math-sqrt-body">' +
            renderLatexInner(radG.content) + '</span></span>';
          i = radG.next;
          continue;
        }
        // \binom{n}{k}
        if (src.startsWith('\\binom', i) && !/[A-Za-z]/.test(src[i + 6] || '')) {
          var binTop = readGroupOrAtom(i + 6);
          var binBot = readGroupOrAtom(binTop.next);
          out += '<span class="math-binom">(<span class="math-frac"><span class="math-frac-num">' +
            renderLatexInner(binTop.content) + '</span><span class="math-frac-den math-binom-den">' +
            renderLatexInner(binBot.content) + '</span></span>)</span>';
          i = binBot.next;
          continue;
        }
        // \begin{env}...\end{env}
        var beginMatch = src.slice(i).match(/^\\begin\{([A-Za-z*]+)\}/);
        if (beginMatch) {
          var envName = beginMatch[1];
          var endTag = '\\end{' + envName + '}';
          var endPos = src.indexOf(endTag, i + beginMatch[0].length);
          if (endPos !== -1) {
            var envBody = src.slice(i + beginMatch[0].length, endPos);
            var rows = envBody.split('\\\\').map(function (r) { return r.trim(); }).filter(Boolean);
            var isMatrix = /matrix/.test(envName);
            var isCases = envName === 'cases';
            var lDelim = envName === 'pmatrix' ? '(' : (envName === 'bmatrix' ? '[' : (envName === 'vmatrix' ? '|' : (isCases ? '{' : '')));
            var rDelim = envName === 'pmatrix' ? ')' : (envName === 'bmatrix' ? ']' : (envName === 'vmatrix' ? '|' : ''));
            var rowsHtml = rows.map(function (row) {
              var cols = row.split('&').map(function (c) { return '<td>' + renderLatexInner(c) + '</td>'; }).join('');
              return '<tr>' + cols + '</tr>';
            }).join('');
            out += '<span class="math-env">' +
              (lDelim ? '<span class="math-delim">' + escHtml(lDelim) + '</span>' : '') +
              '<table class="math-matrix' + (isMatrix ? ' is-matrix' : '') + '"><tbody>' + rowsHtml + '</tbody></table>' +
              (rDelim ? '<span class="math-delim">' + escHtml(rDelim) + '</span>' : '') +
              '</span>';
            i = endPos + endTag.length;
            continue;
          }
        }
        // \text{...} / \mathrm{...} / \mathbf{...} / \mathcal{...}
        var textCmd = src.slice(i).match(/^\\(text|textrm|mathrm|mathbf|mathit|operatorname)\b/);
        if (textCmd) {
          var tg = readGroupOrAtom(i + textCmd[0].length);
          if (textCmd[1] === 'mathbf') {
            out += '<strong>' + renderLatexInner(tg.content) + '</strong>';
          } else {
            out += '<span class="math-rm">' + escHtml(tg.content) + '</span>';
          }
          i = tg.next;
          continue;
        }
        // \mathbb{R} etc.
        var bbCmd = src.slice(i).match(/^\\mathbb\{([A-Za-z]+)\}/);
        if (bbCmd) {
          var fullBb = bbCmd[0];
          out += GREEK_AND_SYMBOLS[fullBb] || escHtml(bbCmd[1]);
          i += fullBb.length;
          continue;
        }
        // \hat{x}, \bar{x}, \vec{x}, \tilde{x}, \overline{x}
        var accentCmd = src.slice(i).match(/^\\(hat|bar|vec|tilde|overline|underline)\b/);
        if (accentCmd) {
          var ag = readGroupOrAtom(i + accentCmd[0].length);
          out += '<span class="math-accent math-accent-' + accentCmd[1] + '">' + renderLatexInner(ag.content) + '</span>';
          i = ag.next;
          continue;
        }
        // \left / \right delimiters
        if (src.startsWith('\\left', i) && !/[A-Za-z]/.test(src[i + 5] || '')) {
          i += 5;
          continue;
        }
        if (src.startsWith('\\right', i) && !/[A-Za-z]/.test(src[i + 6] || '')) {
          i += 6;
          continue;
        }
        // Named commands/symbols
        var cmdMatch = src.slice(i).match(/^\\([A-Za-z]+|[%{}\\_ ])/);
        if (cmdMatch) {
          var tok = cmdMatch[0];
          if (tok === '\\ ') {
            out += '&nbsp;';
          } else if (tok === '\\_') {
            out += '_';
          } else if (GREEK_AND_SYMBOLS[tok]) {
            out += GREEK_AND_SYMBOLS[tok];
          } else if (tok === '\\quad') {
            out += '&emsp;';
          } else if (tok === '\\qquad') {
            out += '&emsp;&emsp;';
          } else if (tok === '\\sin' || tok === '\\cos' || tok === '\\tan' || tok === '\\log' ||
                     tok === '\\ln' || tok === '\\exp' || tok === '\\lim' || tok === '\\max' ||
                     tok === '\\min' || tok === '\\arg' || tok === '\\det' || tok === '\\mod') {
            out += '<span class="math-op">' + escHtml(tok.slice(1)) + '</span>';
          } else {
            out += escHtml(tok.slice(1));
          }
          i += tok.length;
          continue;
        }
        if (src.slice(i, i + 2) === '\\\\') {
          out += '<br>';
          i += 2;
          continue;
        }
        out += '\\';
        i++;
        continue;
      }

      if (ch === '^' || ch === '_') {
        var isSup = ch === '^';
        var subG = readGroupOrAtom(i + 1);
        out += '<' + (isSup ? 'sup' : 'sub') + ' class="math-' + (isSup ? 'sup' : 'sub') + '">' +
          renderLatexInner(subG.content) + '</' + (isSup ? 'sup' : 'sub') + '>';
        i = subG.next;
        continue;
      }

      if (ch === '{') {
        var close = findMatchingBrace(src, i);
        if (close !== -1) {
          out += renderLatexInner(src.slice(i + 1, close));
          i = close + 1;
          continue;
        }
      }

      if (ch === '&') {
        out += '&emsp;';
        i++;
        continue;
      }

      out += escHtml(ch);
      i++;
    }

    return out;
  }

  function renderMathBlock(tex) {
    return '<div class="math-block" role="math" aria-label="' + escHtml(tex.trim()) + '">' +
      renderLatexInner(tex) + '</div>';
  }

  function renderMathInline(tex) {
    return '<span class="math-inline" role="math" aria-label="' + escHtml(tex.trim()) + '">' +
      renderLatexInner(tex) + '</span>';
  }

  function renderInlineText(raw) {
    // Protect inline code spans, math spans, and citation markers [n] before formatting
    var placeholders = [];
    function stash(html) {
      var id = '\u0000P' + placeholders.length + '\u0000';
      placeholders.push(html);
      return id;
    }

    var s = String(raw || '');

    // Inline code `...`
    s = s.replace(/`([^`\n]+?)`/g, function (_, code) {
      return stash('<code class="md-inline-code">' + escHtml(code) + '</code>');
    });

    // Inline LaTeX \( ... \)
    s = s.replace(/\\\((.+?)\\\)/g, function (_, tex) {
      return stash(renderMathInline(tex));
    });

    // Inline LaTeX $ ... $ (avoid matching currency like $50 and $100 or escaped \$)
    s = s.replace(/\$([^\n$]+?)\$/g, function (full, tex, offset, whole) {
      if (!tex || /^\s|\s$/.test(tex)) return full;
      if (/^\d+(?:[.,]\d+)?$/.test(tex.trim())) return full;
      var prev = offset > 0 ? whole[offset - 1] : '';
      if (prev === '\\') return full;
      return stash(renderMathInline(tex));
    });

    // Escape remaining text safely
    s = escHtml(s);

    // Links [label](https://...) — allow only http/https/relative safe links (stashed before citation matching)
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, function (_, label, href) {
      var cleanHref = href.replace(/&amp;/g, '&');
      if (/^(https?:\/\/|\/|#)/i.test(cleanHref)) {
        return stash('<a href="' + escHtml(cleanHref) + '" target="_blank" rel="noopener noreferrer">' + label + '</a>');
      }
      return label;
    });

    // Inline citation chips [1] or [1, 2] become clickable marker spans (wired by caller if desired)
    s = s.replace(/\[(\d+(?:\s*,\s*\d+)*)\]/g, function (full, nums) {
      return stash('<span class="inline-cite-ref" data-cite-nums="' + escHtml(nums.replace(/\s+/g, '')) + '">[' + escHtml(nums) + ']</span>');
    });

    // Bold + italic
    s = s.replace(/\*\*\*([^*\n]+?)\*\*\*/g, '<strong><em>$1</em></strong>');
    s = s.replace(/\*\*([^*\n]+?)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/__([^_\n]+?)__/g, '<strong>$1</strong>');
    s = s.replace(/(^|[\s(])\*([^*\n]+?)\*(?=[\s).,!?:;]|$)/g, '$1<em>$2</em>');
    s = s.replace(/(^|[\s(])_([^_\n]+?)_(?=[\s).,!?:;]|$)/g, '$1<em>$2</em>');
    s = s.replace(/~~([^~\n]+?)~~/g, '<del>$1</del>');

    // Restore placeholders
    return s.replace(/\u0000P(\d+)\u0000/g, function (_, idx) {
      return placeholders[Number(idx)] || '';
    });
  }

  function renderTable(lines) {
    function splitCells(rowLine) {
      var trimmed = rowLine.trim().replace(/^\|/, '').replace(/\|$/, '');
      return trimmed.split('|').map(function (c) { return c.trim(); });
    }
    if (lines.length < 2) return '';
    var headers = splitCells(lines[0]);
    var html = '<div class="md-table-wrap"><table class="md-table"><thead><tr>';
    for (var h = 0; h < headers.length; h++) {
      html += '<th>' + renderInlineText(headers[h]) + '</th>';
    }
    html += '</tr></thead><tbody>';
    for (var r = 2; r < lines.length; r++) {
      var cells = splitCells(lines[r]);
      html += '<tr>';
      for (var c = 0; c < headers.length; c++) {
        html += '<td>' + renderInlineText(cells[c] || '') + '</td>';
      }
      html += '</tr>';
    }
    html += '</tbody></table></div>';
    return html;
  }

  function isTableSeparator(line) {
    return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(line);
  }

  function renderBlocks(text) {
    var lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
    var out = [];
    var i = 0;

    while (i < lines.length) {
      var line = lines[i];

      if (!line.trim()) {
        i++;
        continue;
      }

      // Block math $$...$$ or \[...\]
      if (/^\s*(\$\$|\\\[)/.test(line)) {
        var openToken = line.trim().startsWith('$$') ? '$$' : '\\[';
        var closeToken = openToken === '$$' ? '$$' : '\\]';
        var trimmedStart = line.trim();
        var afterOpen = trimmedStart.slice(openToken.length);
        var sameLineClose = afterOpen.indexOf(closeToken);
        if (sameLineClose !== -1) {
          out.push(renderMathBlock(afterOpen.slice(0, sameLineClose)));
          i++;
          continue;
        }
        var mathLines = [afterOpen];
        i++;
        while (i < lines.length) {
          var closeIdx = lines[i].indexOf(closeToken);
          if (closeIdx !== -1) {
            mathLines.push(lines[i].slice(0, closeIdx));
            i++;
            break;
          }
          mathLines.push(lines[i]);
          i++;
        }
        out.push(renderMathBlock(mathLines.join('\n')));
        continue;
      }

      // Headings
      var headingMatch = line.match(/^\s{0,3}(#{1,6})\s+(.+?)\s*#*$/);
      if (headingMatch) {
        var level = headingMatch[1].length;
        out.push('<h' + level + ' class="md-h md-h' + level + '">' + renderInlineText(headingMatch[2]) + '</h' + level + '>');
        i++;
        continue;
      }

      // Horizontal rule
      if (/^\s{0,3}([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) {
        out.push('<hr class="md-hr">');
        i++;
        continue;
      }

      // Blockquote
      if (/^\s{0,3}>\s?/.test(line)) {
        var quoteLines = [];
        while (i < lines.length && /^\s{0,3}>\s?/.test(lines[i])) {
          quoteLines.push(lines[i].replace(/^\s{0,3}>\s?/, ''));
          i++;
        }
        out.push('<blockquote class="md-quote">' + renderBlocks(quoteLines.join('\n')) + '</blockquote>');
        continue;
      }

      // Markdown Table
      if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        var tableLines = [line, lines[i + 1]];
        i += 2;
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
          tableLines.push(lines[i]);
          i++;
        }
        out.push(renderTable(tableLines));
        continue;
      }

      // Unordered / Ordered Lists
      if (/^\s*([-*+]|\d+\.)\s+/.test(line)) {
        var ordered = /^\s*\d+\.\s+/.test(line);
        var tag = ordered ? 'ol' : 'ul';
        var listHtml = '<' + tag + ' class="md-list">';
        while (i < lines.length) {
          var itemMatch = ordered
            ? lines[i].match(/^\s*\d+\.\s+(.*)$/)
            : lines[i].match(/^\s*[-*+]\s+(.*)$/);
          if (!itemMatch) break;
          var itemText = itemMatch[1];
          i++;
          while (i < lines.length && lines[i].trim() && !/^\s*([-*+]|\d+\.|#{1,6}|>|```|~~~|\$\$|\\\[)/.test(lines[i]) && !isTableSeparator(lines[i + 1] || '')) {
            itemText += ' ' + lines[i].trim();
            i++;
          }
          listHtml += '<li>' + renderInlineText(itemText) + '</li>';
        }
        listHtml += '</' + tag + '>';
        out.push(listHtml);
        continue;
      }

      // Paragraph
      var para = [line];
      i++;
      while (i < lines.length && lines[i].trim() &&
             !/^\s{0,3}(#{1,6}\s|>|[-*+]\s|\d+\.\s|\$\$|\\\[|([-*_])\s*\1\s*\1)/.test(lines[i]) &&
             !(lines[i].includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]))) {
        para.push(lines[i]);
        i++;
      }
      out.push('<p class="md-p">' + renderInlineText(para.join(' ')) + '</p>');
    }

    return out.join('');
  }

  function renderRichAnswer(text) {
    var src = String(text || '');
    if (!src.trim()) return '';

    // Extract fenced code blocks (even unclosed ones during streaming!)
    var codeBlocks = [];
    var lines = src.replace(/\r\n?/g, '\n').split('\n');
    var nonCode = [];
    var inFence = false;
    var fenceChar = '';
    var fenceLang = '';
    var buf = [];

    for (var i = 0; i < lines.length; i++) {
      var line = lines[i];
      if (!inFence) {
        var openMatch = line.match(/^\s*(`{3,}|~{3,})\s*([A-Za-z0-9_+#.-]*)\s*$/);
        if (openMatch) {
          inFence = true;
          fenceChar = openMatch[1][0];
          fenceLang = openMatch[2] || 'text';
          buf = [];
        } else {
          nonCode.push(line);
        }
      } else {
        var closeRe = new RegExp('^\\s*' + (fenceChar === '`' ? '`{3,}' : '~{3,}') + '\\s*$');
        if (closeRe.test(line)) {
          var token = '\n\n@@CODEBLOCK_' + codeBlocks.length + '@@\n\n';
          codeBlocks.push({ lang: fenceLang, code: buf.join('\n') });
          nonCode.push(token);
          inFence = false;
          fenceLang = '';
          buf = [];
        } else {
          buf.push(line);
        }
      }
    }
    if (inFence) {
      var unclosedToken = '\n\n@@CODEBLOCK_' + codeBlocks.length + '@@\n\n';
      codeBlocks.push({ lang: fenceLang, code: buf.join('\n'), streaming: true });
      nonCode.push(unclosedToken);
    }

    var rendered = renderBlocks(nonCode.join('\n'));
    rendered = rendered.replace(/<p class="md-p">@@CODEBLOCK_(\d+)@@<\/p>|@@CODEBLOCK_(\d+)@@/g, function (_, a, b) {
      var idx = Number(a !== undefined ? a : b);
      var block = codeBlocks[idx];
      if (!block) return '';
      var copyIcon = (global.FolioIcons && typeof global.FolioIcons.svg === 'function')
        ? global.FolioIcons.svg('copy')
        : '';
      return '<div class="code-block">' +
        '<div class="code-block-header">' +
          '<span class="code-lang">' + escHtml(block.lang || 'text') + '</span>' +
          '<button type="button" class="code-copy-btn">' + copyIcon + '<span class="code-copy-label">Copy</span></button>' +
        '</div>' +
        '<pre class="code-pre"><code>' + escHtml(block.code) + '</code></pre>' +
      '</div>';
    });

    return '<div class="rich-answer">' + rendered + '</div>';
  }

  function wireRichAnswerHandlers(container, onCiteClick) {
    if (!container) return;
    function setCopyBtnState(btn, copied) {
      var iconName = copied ? 'check' : 'copy';
      var iconHtml = (global.FolioIcons && typeof global.FolioIcons.svg === 'function')
        ? global.FolioIcons.svg(iconName)
        : '';
      btn.classList.toggle('is-copied', !!copied);
      btn.innerHTML = iconHtml + '<span class="code-copy-label">' + (copied ? 'Copied' : 'Copy') + '</span>';
    }
    container.querySelectorAll('.code-copy-btn').forEach(function (btn) {
      btn.onclick = function () {
        var pre = btn.closest('.code-block')?.querySelector('pre code');
        var txt = pre ? pre.textContent : '';
        if (!txt) return;
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(txt).then(function () {
            setCopyBtnState(btn, true);
            setTimeout(function () { setCopyBtnState(btn, false); }, 1500);
          }).catch(function () {
            btn.textContent = 'Failed';
          });
        } else {
          var ta = document.createElement('textarea');
          ta.value = txt;
          ta.style.position = 'fixed';
          ta.style.opacity = '0';
          document.body.appendChild(ta);
          ta.select();
          try { document.execCommand('copy'); setCopyBtnState(btn, true); } catch (_) {}
          ta.remove();
          setTimeout(function () { setCopyBtnState(btn, false); }, 1500);
        }
      };
    });
    if (typeof onCiteClick === 'function') {
      container.querySelectorAll('.inline-cite-ref').forEach(function (el) {
        el.onclick = function () {
          var nums = String(el.dataset.citeNums || '').split(',').map(Number).filter(Boolean);
          if (nums.length) onCiteClick(nums[0]);
        };
      });
    }
  }

  function renderPassage(text) {
    // Render delimited math only. OCR prose, markup and code stay literal.
    const pattern = /```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]*`|\\\(([\s\S]*?)\\\)|\\\[([\s\S]*?)\\\]|\$\$([\s\S]*?)\$\$|\$([^\s$][^$\n]*?)\$/g;
    let output = '', end = 0;
    for (const match of text.matchAll(pattern)) {
      output += escHtml(text.slice(end, match.index));
      const tex = match[1] ?? match[2] ?? match[3] ?? match[4];
      if (tex == null || tex.length > 4000 || (match[4] && /\s$/.test(tex))) output += escHtml(match[0]);
      else output += match[2] != null || match[3] != null ? renderMathBlock(tex) : renderMathInline(tex);
      end = match.index + match[0].length;
    }
    return output + escHtml(text.slice(end));
  }

  function extractHighlightTerms(query) {
    const raw = String(query || '').match(/[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*/g) || [];
    const seen = new Set();
    const out = [];
    for (const tok of raw) {
      const cf = tok.toLowerCase();
      if (cf.length < 2 || seen.has(cf)) continue;
      seen.add(cf);
      out.push(tok);
      if (out.length >= 16) break;
    }
    return out.sort((a, b) => b.length - a.length);
  }

  function highlightRenderedHtml(html, query) {
    const src = String(html || '');
    const terms = extractHighlightTerms(query);
    if (!src || !terms.length) return src;
    const escaped = terms.map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
    const termRe = new RegExp('(' + escaped.join('|') + ')', 'gi');
    const tokenRe = /(<\/?[^>]+>)|(&[a-zA-Z0-9#]+;)|([^<&]+)/g;
    let out = '';
    const stack = [];
    let match;
    while ((match = tokenRe.exec(src)) !== null) {
      const tag = match[1];
      const entity = match[2];
      const text = match[3];
      if (tag) {
        out += tag;
        if (/^<!/.test(tag) || /\/>$/.test(tag)) continue;
        const closeMatch = tag.match(/^<\/\s*([a-zA-Z0-9]+)/);
        if (closeMatch) {
          const tName = closeMatch[1].toLowerCase();
          for (let i = stack.length - 1; i >= 0; i--) {
            if (stack[i].name === tName) {
              stack.splice(i);
              break;
            }
          }
        } else {
          const openMatch = tag.match(/^<\s*([a-zA-Z0-9]+)/);
          if (openMatch) {
            const tName = openMatch[1].toLowerCase();
            if (!['br', 'hr', 'img', 'input', 'meta', 'link'].includes(tName)) {
              const isProtected =
                /role\s*=\s*["']math["']/i.test(tag) ||
                /class\s*=\s*["'][^"']*(?:\bmath-inline\b|\bmath-block\b|\bmd-pre\b|\bfolio-hl\b)/i.test(tag) ||
                tName === 'code' ||
                tName === 'pre' ||
                tName === 'mark';
              stack.push({ name: tName, protected: isProtected || (stack.length ? stack[stack.length - 1].protected : false) });
            }
          }
        }
      } else if (entity) {
        out += entity;
      } else if (text) {
        const inProtected = stack.length > 0 && stack[stack.length - 1].protected;
        out += inProtected ? text : text.replace(termRe, '<mark class="folio-hl">$1</mark>');
      }
    }
    return out;
  }

  function highlightPassage(text, query) {
    return highlightRenderedHtml(renderPassage(text || ''), query);
  }

  global.FolioMarkdownMath = {
    renderPassage: renderPassage,
    highlightPassage: highlightPassage,
    highlightRenderedHtml: highlightRenderedHtml,
    renderRichAnswer: renderRichAnswer,
    wireRichAnswerHandlers: wireRichAnswerHandlers,
    renderLatexInner: renderLatexInner,
  };
  global.renderRichAnswer = renderRichAnswer;
})(window);

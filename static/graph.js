// Obsidian-style Interactive 60fps Canvas Academic Knowledge Graph
// Supports radial hierarchical + live damped spring-repulsion physics,
// color-coded node types, fallback & animated dashed shares_topic edges,
// hover spotlight, momentum pan/zoom, camera fly-to, fullscreen toggle,
// node inspector, split-pane compact mode, and "Scope chat to this node/unit".

(function (global) {
  'use strict';

  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));

  const iconSvg = (name, cls = '') => (
    global.FolioIcons && typeof global.FolioIcons.svg === 'function'
      ? global.FolioIcons.svg(name, cls)
      : ''
  );

  const nodeTypeIcon = (nodeType, cls = '') => (
    global.FolioIcons && typeof global.FolioIcons.nodeIcon === 'function'
      ? global.FolioIcons.nodeIcon(nodeType, cls)
      : iconSvg('file', cls)
  );

  const GRAPH_PALETTE = {
    course_handout: { color: '#f59e0b', label: 'Course Handout', tier: 0, shape: 'hex' },
    unit: { color: '#3b82f6', label: 'Unit', tier: 1, shape: 'circle' },
    unit_ppt: { color: '#10b981', label: 'Unit PPT / Notes', tier: 2, shape: 'rect' },
    practice_set: { color: '#06b6d4', label: 'Practice Set', tier: 3, shape: 'rect' },
    practice_question: { color: '#14b8a6', label: 'Practice Question', tier: 4, shape: 'circle' },
    pyq_paper: { color: '#a855f7', label: 'PYQ Paper', tier: 5, shape: 'rect' },
    pyq_question: { color: '#ec4899', label: 'Specific PYQ Question', tier: 6, shape: 'circle' },
    pending_cluster: { color: '#64748b', label: 'Pending Syllabus', tier: 7, shape: 'diamond' },
    source: { color: '#10b981', label: 'Source', tier: 2, shape: 'rect' },
    entity: { color: '#d8a56d', label: 'Concept / Entity', tier: 4, shape: 'circle' },
    concept: { color: '#d8a56d', label: 'Concept / Entity', tier: 4, shape: 'circle' },
  };

  const ACADEMIC_TYPES = new Set([
    'course_handout', 'unit', 'unit_ppt', 'practice_set',
    'practice_question', 'pyq_paper', 'pyq_question', 'pending_cluster'
  ]);

  const WORLD_CX = 460;
  const WORLD_CY = 280;

  function safeParseJson(value, fallback) {
    if (value !== null && value !== undefined && typeof value === 'object') return value;
    if (typeof value === 'string' && value.trim()) {
      try { return JSON.parse(value); } catch (_) { return fallback; }
    }
    return fallback;
  }

  function normalizeTopics(raw) {
    const val = safeParseJson(raw, raw);
    if (Array.isArray(val)) return val.map(x => String(x || '').trim()).filter(Boolean);
    if (typeof val === 'string' && val.trim()) {
      return val.split(/[,;]/).map(s => s.trim()).filter(Boolean);
    }
    return [];
  }

  function nodeMeta(type, customColor) {
    const key = String(type || 'entity').toLowerCase();
    const base = GRAPH_PALETTE[key] || GRAPH_PALETTE.entity;
    return {
      color: customColor || base.color,
      label: base.label,
      tier: base.tier,
      shape: base.shape,
      key,
    };
  }

  function normalizeGraphPayload(payload) {
    const rawEdges = Array.isArray(payload) ? payload : (payload?.edges || []);
    const rawNodes = Array.isArray(payload) ? [] : (payload?.nodes || []);

    const nodeMap = new Map();
    for (const n of rawNodes) {
      const id = String(n.node_id || n.id || '');
      if (!id) continue;
      const type = String(n.node_type || n.type || 'entity').toLowerCase();
      const metaObj = safeParseJson(n.meta ?? n.meta_json, {});
      const topics = normalizeTopics(n.topics ?? n.topics_json ?? metaObj?.topics);
      const unitNum = n.unit_number !== undefined && n.unit_number !== null && n.unit_number !== ''
        ? Number(n.unit_number)
        : null;
      nodeMap.set(id, {
        id,
        node_id: id,
        label: String(n.label || n.name || id),
        type,
        node_type: type,
        color: n.color || nodeMeta(type).color,
        unit_number: Number.isFinite(unitNum) ? unitNum : null,
        unit_title: n.unit_title ? String(n.unit_title) : '',
        doc_type: n.doc_type ? String(n.doc_type) : '',
        source_id: n.source_id ?? n.s ?? null,
        span_id: n.span_id ?? n.evidence_span_id ?? null,
        loc: n.loc ? String(n.loc) : '',
        summary_tag: n.summary_tag ? String(n.summary_tag) : '',
        topics,
        preview: n.preview ? String(n.preview) : '',
        is_center: Boolean(n.is_center || type === 'course_handout'),
        course_key: n.course_key || metaObj?.course_key || '',
        unit_key: n.unit_key || metaObj?.unit_key || '',
        parent_id: n.parent_id || metaObj?.parent_id || '',
        meta: metaObj,
      });
    }

    const edges = rawEdges.map((row, idx) => {
      const srcId = String(row.src_id || row.a_id || '');
      const dstId = String(row.dst_id || row.b_id || '');
      const rawA = row.a ?? '';
      const aType = String(row.a_type || nodeMap.get(srcId)?.type || (rawA ? 'entity' : 'source')).toLowerCase();
      const aLabel = String(rawA || nodeMap.get(srcId)?.label || row.name || 'Source');
      const aId = srcId || (aType === 'source'
        ? 'source:' + (row.s != null ? row.s : aLabel.toLowerCase())
        : 'entity:' + aLabel.toLowerCase());

      const bType = String(row.b_type || nodeMap.get(dstId)?.type || 'entity').toLowerCase();
      const bLabel = String(row.b || nodeMap.get(dstId)?.label || '');
      const bId = dstId || (bType + ':' + bLabel.toLowerCase());

      if (!nodeMap.has(aId)) {
        nodeMap.set(aId, {
          id: aId,
          node_id: aId,
          label: aLabel,
          type: aType,
          node_type: aType,
          color: nodeMeta(aType).color,
          unit_number: null,
          unit_title: '',
          doc_type: '',
          source_id: aType === 'source' && row.s != null ? row.s : (row.source_id ?? null),
          span_id: row.evidence ?? row.evidence_span_id ?? null,
          loc: row.loc ? String(row.loc) : '',
          summary_tag: '',
          topics: [],
          preview: '',
          is_center: aType === 'course_handout',
          course_key: row.course_key ? String(row.course_key) : '',
          unit_key: '',
          parent_id: '',
          meta: {},
        });
      }
      if (bId && !nodeMap.has(bId)) {
        nodeMap.set(bId, {
          id: bId,
          node_id: bId,
          label: bLabel || bId,
          type: bType,
          node_type: bType,
          color: nodeMeta(bType).color,
          unit_number: null,
          unit_title: '',
          doc_type: '',
          source_id: bType === 'source' && row.s != null ? row.s : null,
          span_id: row.evidence ?? row.evidence_span_id ?? null,
          loc: row.loc ? String(row.loc) : '',
          summary_tag: '',
          topics: [],
          preview: '',
          is_center: bType === 'course_handout',
          course_key: row.course_key ? String(row.course_key) : '',
          unit_key: '',
          parent_id: '',
          meta: {},
        });
      }

      const rel = String(row.rel || '');
      const edgeMeta = safeParseJson(row.meta ?? row.meta_json, {});
      const sharedTopics = normalizeTopics(row.shared_topics ?? edgeMeta?.shared_topics);
      const isInferred = Boolean(row.is_inferred ?? edgeMeta?.is_inferred ?? rel === 'shares_topic');
      const style = row.style === 'dashed' || rel === 'shares_topic' || isInferred ? 'dashed' : 'solid';

      return {
        ...row,
        edge_id: row.edge_id || (aId + '|' + rel + '|' + bId + '|' + idx),
        a: aLabel,
        b: bLabel,
        aId,
        bId,
        aType,
        bType,
        rel,
        style,
        course_key: row.course_key || edgeMeta?.course_key || '',
        is_inferred: isInferred,
        shared_topics: sharedTopics,
        evidence: row.evidence ?? row.evidence_span_id ?? null,
        s: row.s ?? row.source_id ?? null,
        name: row.name || aLabel,
        loc: row.loc || '',
        support_count: Math.max(1, Number(row.support_count || 1)),
        source_count: Math.max(1, Number(row.source_count || 1)),
      };
    });

    return {
      nodeMap,
      edges,
      stats: Array.isArray(payload) ? null : (payload?.stats || null),
      coverage: Array.isArray(payload) ? null : (payload?.coverage || null),
      truncated: Boolean(payload?.truncated),
      totalEdges: Number(payload?.total_edges ?? edges.length),
    };
  }

  function graphLayout(nodeIds, edges, nodeMap) {
    const width = 920, height = 560;
    const cx = WORLD_CX, cy = WORLD_CY;
    const count = Math.max(1, nodeIds.length);
    const hasAcademic = nodeIds.some(id => ACADEMIC_TYPES.has(nodeMap?.get(id)?.type));

    const points = new Map();
    const targets = new Map();

    if (hasAcademic && nodeMap) {
      // Assign layout sectors from explicit structural attributes (unit_key / course_key / parent_id)
      // rather than propagating unit numbers across arbitrary edges.
      function resolveStructuralSector(id) {
        const seen = new Set();
        let cur = nodeMap.get(id);
        let depth = 0;
        while (cur && depth < 4) {
          if (cur.unit_key) return String(cur.unit_key);
          if (cur.unit_number !== null && cur.unit_number !== undefined) {
            const cPrefix = cur.course_key ? String(cur.course_key) + ':' : '';
            return cPrefix + 'u:' + String(cur.unit_number);
          }
          const pid = cur.parent_id;
          if (!pid || seen.has(pid) || !nodeMap.has(pid)) break;
          seen.add(pid);
          cur = nodeMap.get(pid);
          depth += 1;
        }
        return 'none';
      }

      const nodeSector = new Map();
      for (const id of nodeIds) {
        nodeSector.set(id, resolveStructuralSector(id));
      }

      const sectors = [...new Set([...nodeSector.values()].filter(s => s && s !== 'none'))].sort((a, b) => {
        const na = Number((a.match(/(?:^|:)u:(\d+)$/) || [])[1] ?? NaN);
        const nb = Number((b.match(/(?:^|:)u:(\d+)$/) || [])[1] ?? NaN);
        const ca = a.includes(':u:') ? a.split(':u:')[0] : '';
        const cb = b.includes(':u:') ? b.split(':u:')[0] : '';
        if (ca !== cb) return ca.localeCompare(cb);
        if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
        return a.localeCompare(b);
      });
      const sectorAngles = new Map();
      sectors.forEach((sec, idx) => {
        sectorAngles.set(sec, (idx / Math.max(1, sectors.length)) * Math.PI * 2 - Math.PI / 2);
      });

      const buckets = new Map();
      for (const id of nodeIds) {
        const n = nodeMap.get(id) || { type: 'entity', is_center: false };
        const tier = n.is_center ? 0 : nodeMeta(n.type).tier;
        const sec = nodeSector.get(id) || 'none';
        const key = sec + '|' + tier;
        if (!buckets.has(key)) buckets.set(key, []);
        buckets.get(key).push(id);
      }

      const tierRadii = [0, 155, 265, 360, 445, 520, 585, 540];
      const wedgeWidth = (Math.PI * 1.72) / Math.max(2, sectors.length || 4);

      nodeIds.forEach((id, i) => {
        const n = nodeMap.get(id) || { type: 'entity', is_center: false };
        const tier = n.is_center ? 0 : nodeMeta(n.type).tier;
        const sec = nodeSector.get(id) || 'none';
        const key = sec + '|' + tier;
        const siblings = buckets.get(key) || [id];
        const sibIdx = siblings.indexOf(id);
        const sibCount = siblings.length;

        let x = cx, y = cy;
        if (tier === 0) {
          x = cx + (sibCount > 1 ? (sibIdx - (sibCount - 1) / 2) * 84 : 0);
          y = cy;
        } else if (n.type === 'pending_cluster' || sec === 'none') {
          const baseAngle = n.type === 'pending_cluster'
            ? Math.PI * 0.78
            : Math.PI * 0.78 + ((sibIdx + 1) / (sibCount + 1) - 0.5) * 0.95;
          const r = n.type === 'pending_cluster' ? 280 : 340;
          x = cx + r * 1.15 * Math.cos(baseAngle);
          y = cy + r * 0.95 * Math.sin(baseAngle);
        } else {
          const baseAngle = sectorAngles.get(sec) ?? ((i / count) * Math.PI * 2);
          const spread = sibCount > 1
            ? ((sibIdx / (sibCount - 1)) - 0.5) * Math.min(wedgeWidth, 0.34 * (sibCount - 1))
            : 0;
          const angle = baseAngle + spread;
          const r = tierRadii[Math.min(tier, tierRadii.length - 1)];
          x = cx + r * 1.15 * Math.cos(angle);
          y = cy + r * 0.95 * Math.sin(angle);
        }

        points.set(id, { x, y, anchorX: x, anchorY: y, pinned: Boolean(n.is_center && sibCount === 1) });
        targets.set(id, { x, y, pinned: Boolean(n.is_center && sibCount === 1) });
      });
    } else {
      // Hub-and-cluster radial layout for general / business entity graphs
      const degMap = new Map(nodeIds.map(id => [id, 0]));
      const adjMap = new Map(nodeIds.map(id => [id, []]));
      for (const e of edges) {
        if (!degMap.has(e.aId) || !degMap.has(e.bId) || e.aId === e.bId) continue;
        degMap.set(e.aId, degMap.get(e.aId) + 1);
        degMap.set(e.bId, degMap.get(e.bId) + 1);
        adjMap.get(e.aId).push(e.bId);
        adjMap.get(e.bId).push(e.aId);
      }
      const visited = new Set();
      const components = [];
      for (const id of [...nodeIds].sort((a, b) => (degMap.get(b) || 0) - (degMap.get(a) || 0))) {
        if (visited.has(id)) continue;
        const comp = [];
        const q = [id];
        visited.add(id);
        while (q.length) {
          const cur = q.shift();
          comp.push(cur);
          for (const nb of (adjMap.get(cur) || [])) {
            if (!visited.has(nb)) {
              visited.add(nb);
              q.push(nb);
            }
          }
        }
        components.push(comp);
      }
      const clusterCols = Math.max(1, Math.ceil(Math.sqrt(components.length)));
      components.forEach((comp, cIdx) => {
        comp.sort((a, b) => (degMap.get(b) || 0) - (degMap.get(a) || 0));
        const col = cIdx % clusterCols;
        const row = Math.floor(cIdx / clusterCols);
        const clusterCx = cx + (col - (clusterCols - 1) / 2) * 340;
        const clusterCy = cy + (row - (Math.ceil(components.length / clusterCols) - 1) / 2) * 290;
        const hub = comp[0];
        points.set(hub, { x: clusterCx, y: clusterCy, anchorX: clusterCx, anchorY: clusterCy, pinned: false });
        const others = comp.slice(1);
        const ringCap = 10;
        others.forEach((nid, idx) => {
          const ring = Math.floor(idx / ringCap);
          const posInRing = idx % ringCap;
          const totalInRing = Math.min(ringCap, others.length - ring * ringCap);
          const angle = (posInRing / Math.max(1, totalInRing)) * Math.PI * 2 + ring * 0.35;
          const r = 135 + ring * 95;
          const px = clusterCx + r * Math.cos(angle);
          const py = clusterCy + r * Math.sin(angle);
          points.set(nid, { x: px, y: py, anchorX: px, anchorY: py, pinned: false });
        });
      });
    }

    const indexById = new Map(nodeIds.map((id, i) => [id, i]));
    const pairList = [];
    const seenPairs = new Set();
    for (const e of edges) {
      const ai = indexById.get(e.aId), bi = indexById.get(e.bId);
      if (ai === undefined || bi === undefined || ai === bi) continue;
      const key = Math.min(ai, bi) + '/' + Math.max(ai, bi);
      if (!seenPairs.has(key)) {
        seenPairs.add(key);
        pairList.push({ a: points.get(e.aId), b: points.get(e.bId), dashed: e.style === 'dashed' });
      }
    }

    const iterations = hasAcademic ? 65 : 80;
    for (let round = 0; round < iterations; round++) {
      const offsets = nodeIds.map(() => ({ x: 0, y: 0 }));
      for (let i = 0; i < nodeIds.length; i++) {
        const a = points.get(nodeIds[i]);
        for (let j = i + 1; j < nodeIds.length; j++) {
          const b = points.get(nodeIds[j]);
          const dx = a.x - b.x, dy = a.y - b.y;
          const d = Math.max(10, Math.hypot(dx, dy));
          const repulse = hasAcademic ? 2600 : 4200;
          const force = repulse / (d * d);
          offsets[i].x += (dx / d) * force * 6;
          offsets[i].y += (dy / d) * force * 6;
          offsets[j].x -= (dx / d) * force * 6;
          offsets[j].y -= (dy / d) * force * 6;
        }
      }
      for (const pair of pairList) {
        const k = pair.dashed ? 0.008 : (hasAcademic ? 0.036 : 0.032);
        const dx = (pair.b.x - pair.a.x) * k;
        const dy = (pair.b.y - pair.a.y) * k;
        pair.a.x += dx; pair.a.y += dy;
        pair.b.x -= dx; pair.b.y -= dy;
      }
      const cooling = 0.65 * (1 - round / (iterations + 12));
      nodeIds.forEach((id, i) => {
        const p = points.get(id);
        const t = targets.get(id);
        if (t?.pinned) {
          p.x = t.x;
          p.y = t.y;
          p.anchorX = t.x;
          p.anchorY = t.y;
          return;
        }
        const pullX = t ? (t.x - p.x) * 0.16 : (cx - p.x) * 0.06;
        const pullY = t ? (t.y - p.y) * 0.16 : (cy - p.y) * 0.08;
        p.x = Math.max(54, Math.min(width - 54, p.x + cooling * (offsets[i].x + pullX)));
        p.y = Math.max(36, Math.min(height - 36, p.y + cooling * (offsets[i].y + pullY)));
        p.anchorX = p.x;
        p.anchorY = p.y;
      });
    }

    return points;
  }

  function hexToRgba(hex, alpha) {
    const clean = String(hex || '#94a3b8').replace('#', '');
    const full = clean.length === 3
      ? clean.split('').map(c => c + c).join('')
      : clean.padEnd(6, '0').slice(0, 6);
    const num = parseInt(full, 16);
    if (!Number.isFinite(num)) return `rgba(148,163,184,${alpha})`;
    const r = (num >> 16) & 255;
    const g = (num >> 8) & 255;
    const b = num & 255;
    return `rgba(${r},${g},${b},${alpha})`;
  }

  function drawRoundedRectPath(ctx, x, y, w, h, r) {
    const rad = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rad, y);
    ctx.arcTo(x + w, y, x + w, y + h, rad);
    ctx.arcTo(x + w, y + h, x, y + h, rad);
    ctx.arcTo(x, y + h, x, y, rad);
    ctx.arcTo(x, y, x + w, y, rad);
    ctx.closePath();
  }

  function shortestConnection(edges, start, end) {
    const neighbors = new Map();
    function add(a, b, edge) {
      if (!neighbors.has(a)) neighbors.set(a, []);
      neighbors.get(a).push({ next: b, edge });
    }
    for (const edge of edges) {
      add(edge.aId, edge.bId, edge);
      add(edge.bId, edge.aId, edge);
    }
    const previous = new Map([[start, null]]);
    const queue = [start];
    for (let i = 0; i < queue.length && !previous.has(end); i++) {
      for (const step of neighbors.get(queue[i]) || []) {
        if (previous.has(step.next)) continue;
        previous.set(step.next, { from: queue[i], edge: step.edge });
        queue.push(step.next);
      }
    }
    if (!previous.has(end)) return null;
    const path = [];
    for (let id = end; id !== start; id = previous.get(id).from) path.push(previous.get(id).edge);
    return path.reverse();
  }

  function mountGraph(root, initial, openEvidence, searchWorkspace, currentView = () => true, onScopeChat = null, options = {}) {
    const isCompact = Boolean(options?.compact);
    const onRelink = typeof options?.onRelink === 'function' ? options.onRelink : null;

    let parsed = normalizeGraphPayload(initial);
    let nodeMap = parsed.nodeMap;
    let edges = parsed.edges;
    let stats = parsed.stats;
    let coverage = parsed.coverage;
    let truncated = parsed.truncated;
    let totalEdges = parsed.totalEdges;
    let overviewSnapshot = {
      nodeMap: new Map(nodeMap),
      edges: [...edges],
      stats,
      coverage,
      truncated,
      totalEdges,
    };

    function renderCoverageWarning(container, cov) {
      container.replaceChildren();
      if (!cov) return;
      const zeroEdge = Array.isArray(cov.zero_edge_sources) ? cov.zero_edge_sources : [];
      const zeroSemantic = Array.isArray(cov.zero_semantic_edge_sources) ? cov.zero_semantic_edge_sources : [];
      if (!zeroEdge.length && !zeroSemantic.length) return;
      const readyCount = Number(cov.ready_sources ?? 0);
      const affected = zeroSemantic.length ? zeroSemantic : zeroEdge;
      const box = document.createElement('div');
      box.className = 'graph-coverage-warning';
      box.setAttribute('role', 'status');
      const headline = document.createElement('strong');
      const parts = [];
      if (zeroSemantic.length) {
        parts.push(zeroSemantic.length + (readyCount ? ' of ' + readyCount : '') + ' Ready source' + (zeroSemantic.length === 1 ? '' : 's') + ' ha' + (zeroSemantic.length === 1 ? 's' : 've') + ' 0 semantic edges');
      }
      if (zeroEdge.length) {
        parts.push(zeroEdge.length + ' with 0 graph edges overall');
      }
      headline.textContent = 'Graph coverage notice: ' + parts.join(' · ');
      box.append(headline);

      const chips = document.createElement('div');
      chips.className = 'graph-coverage-sources';
      const previewLimit = 6;
      for (const src of affected.slice(0, previewLimit)) {
        const chip = document.createElement('span');
        chip.className = 'graph-coverage-chip';
        const meta = [src.role, src.year].filter(Boolean).join(' ');
        const edgeNote = Number(src.edge_count || 0) === 0 ? '0 edges' : src.edge_count + ' mentions only';
        chip.textContent = src.name + (meta ? ' (' + meta + ')' : '') + ' · ' + edgeNote;
        chips.append(chip);
      }
      if (affected.length > previewLimit) {
        const extra = document.createElement('span');
        extra.className = 'graph-coverage-chip';
        extra.textContent = '+' + (affected.length - previewLimit) + ' more';
        chips.append(extra);
      }
      box.append(chips);
      container.append(box);
    }

    if (!edges.length && !nodeMap.size) {
      root.innerHTML = '<div class="coverage-slot"></div><div class="empty">No knowledge graph connections yet. Upload a Course Handout, PPT, Practice Set, or PYQ in Sources to build the graph.</div>';
      renderCoverageWarning(root.querySelector('.coverage-slot'), coverage);
      return;
    }

    let isIsolatedFocus = false;
    let timer, version = 0;
    let selectedId = null;
    let hoveredId = null;
    let isFullscreen = false;
    const nodeLimit = isCompact ? 55 : 90;

    root.innerHTML = `
      <div class="coverage-slot"></div>
      <div class="graph-stats-bar" aria-label="Graph metrics"></div>
      <div class="graph-filters ${isCompact ? 'is-compact' : ''}">
        <label>Find node<input class="graph-search" type="search" maxlength="250" placeholder="Search concepts, units, PYQs…" autocomplete="off"></label>
        <label>Node type<select class="graph-node-type"><option value="">All node types</option></select></label>
        <label>Unit<select class="graph-unit"><option value="">All units</option></select></label>
        <label>Relationship<select class="graph-relation"><option value="">All relations</option></select></label>
        <label>Focus<select class="graph-picker"></select></label>
        <div class="graph-filter-actions">
          <button type="button" class="graph-reset" hidden>Reset</button>
          ${onRelink ? `<button type="button" class="graph-relink" title="Rebuild and reconcile academic graph links">${iconSvg('refresh') || '↻'} Relink</button>` : ''}
        </div>
      </div>
      <div class="graph-legend" aria-label="Graph legend">
        <span class="legend-item"><i class="legend-dot" style="background:#f59e0b"></i> Course Handout</span>
        <span class="legend-item"><i class="legend-dot" style="background:#3b82f6"></i> Unit</span>
        <span class="legend-item"><i class="legend-dot" style="background:#10b981"></i> Unit PPT</span>
        <span class="legend-item"><i class="legend-dot" style="background:#06b6d4"></i> Practice Set</span>
        <span class="legend-item"><i class="legend-dot" style="background:#14b8a6"></i> Practice Q</span>
        <span class="legend-item"><i class="legend-dot" style="background:#a855f7"></i> PYQ Paper</span>
        <span class="legend-item"><i class="legend-dot" style="background:#ec4899"></i> PYQ Q</span>
        <span class="legend-item"><i class="legend-dot" style="background:#64748b"></i> Pending</span>
        <span class="legend-item"><span class="legend-line-solid"></span> Hierarchy / Fallback</span>
        <span class="legend-item"><span class="legend-line-dashed"></span> Shared topic</span>
      </div>
      <div class="graph-workspace ${isCompact ? 'is-compact' : ''}">
        <div class="graph-stage">
          <div class="graph-minimap-hint">Drag nodes · Scroll/+- to zoom · Arrow/Tab keys to navigate · Click to inspect</div>
          <div class="graph-tools" aria-label="Map controls">
            <button type="button" data-action="out" title="Zoom out" aria-label="Zoom out">${iconSvg('zoom-out') || '&minus;'}</button>
            <button type="button" data-action="in" title="Zoom in" aria-label="Zoom in">${iconSvg('zoom-in') || '+'}</button>
            <button type="button" data-action="fit" title="Fit to screen" aria-label="Fit">${iconSvg('fit') || 'Fit'}</button>
            <button type="button" data-action="fullscreen" title="Toggle fullscreen" aria-label="Toggle fullscreen">${iconSvg('maximize') || '⛶'}</button>
          </div>
          <canvas class="graph-canvas" tabindex="0" aria-label="Obsidian Knowledge Graph"></canvas>
          <div class="graph-hud" aria-live="off"></div>
          <div class="graph-hover-card graph-tooltip" hidden></div>
        </div>
        <aside class="graph-inspector" aria-label="Node inspector">
          <div class="inspector-empty">Click any node in the graph to inspect its extracted content, tags, connected path, or scope your chat to it.</div>
        </aside>
      </div>
      <p class="graph-count" role="status"></p>
      <section class="graph-details" ${isCompact ? 'hidden' : ''}><h2>Connections</h2><div class="graph-records"></div></section>`;

    const find = selector => root.querySelector(selector);
    const coverageSlot = find('.coverage-slot');
    const statsBar = find('.graph-stats-bar');
    const search = find('.graph-search');
    const nodeTypeSel = find('.graph-node-type');
    const unitSel = find('.graph-unit');
    const relation = find('.graph-relation');
    const picker = find('.graph-picker');
    const resetBtn = find('.graph-reset');
    const relinkBtn = find('.graph-relink');
    const stage = find('.graph-stage');
    const canvas = find('.graph-canvas');
    const ctx = canvas.getContext('2d');
    const hud = find('.graph-hud');
    const tooltip = find('.graph-hover-card');
    const inspector = find('.graph-inspector');
    const fsBtn = find('[data-action="fullscreen"]');

    // Camera & Physics state
    let viewW = 920;
    let viewH = isCompact ? 350 : 520;
    let cam = { x: 0, y: 0, scale: 1 };
    let targetCam = { x: 0, y: 0, scale: 1 };
    let panVel = { x: 0, y: 0 };

    let simNodes = []; // { id, node, meta, x, y, vx, vy, anchorX, anchorY, pinned, radius, degree, alpha }
    let simNodeById = new Map();
    let simEdges = []; // { edge, a, b, isDashed, isFallback, phase, alpha }
    let activeNeighborSet = new Set();
    let physicsEnergy = 1.0;
    let lastSimTime = performance.now();
    let rafId = null;
    let framesRendered = 0;

    // Pointer interaction state
    let pointerState = null; // { mode: 'pan'|'node', pointerId, nodeSim?, startX, startY, lastX, lastY, moved }

    const knownRelations = new Set();
    const knownTypes = new Set();
    const knownUnits = new Set();

    function syncFilterOptions() {
      for (const rel of [...new Set(edges.map(r => r.rel).filter(Boolean))].sort()) {
        if (!knownRelations.has(rel)) {
          knownRelations.add(rel);
          relation.add(new Option(rel.replace(/_/g, ' '), rel));
        }
      }
      for (const n of nodeMap.values()) {
        if (n.type && !knownTypes.has(n.type)) {
          knownTypes.add(n.type);
          nodeTypeSel.add(new Option(nodeMeta(n.type).label, n.type));
        }
        if (n.unit_number !== null && n.unit_number !== undefined && !knownUnits.has(n.unit_number)) {
          knownUnits.add(n.unit_number);
        }
      }
      const currentUnitVal = unitSel.value;
      const unitOptions = ['<option value="">All units</option>'];
      for (const u of [...knownUnits].sort((a, b) => a - b)) {
        unitOptions.push('<option value="' + u + '">Unit ' + u + '</option>');
      }
      if ([...nodeMap.values()].some(n => n.type === 'pending_cluster')) {
        unitOptions.push('<option value="pending">Unassigned / Pending</option>');
      }
      unitSel.innerHTML = unitOptions.join('');
      if (currentUnitVal) unitSel.value = currentUnitVal;
    }

    function renderStatsBar() {
      if (!stats) {
        statsBar.hidden = true;
        return;
      }
      statsBar.hidden = false;
      const chips = [];
      if (stats.unit_count !== undefined) chips.push('<span class="kg-stat">Units: <strong>' + stats.unit_count + '</strong></span>');
      if (Array.isArray(stats.standard_units) && stats.standard_units.length) {
        chips.push('<span class="kg-stat is-standard">Standard path: <strong>Unit ' + stats.standard_units.join(', Unit ') + '</strong></span>');
      }
      if (Array.isArray(stats.fallback_units) && stats.fallback_units.length) {
        chips.push('<span class="kg-stat is-fallback">Direct PYQ fallback: <strong>Unit ' + stats.fallback_units.join(', Unit ') + '</strong></span>');
      }
      if (stats.pending_count) {
        chips.push('<span class="kg-stat is-pending">Pending syllabus: <strong>' + stats.pending_count + '</strong></span>');
      }
      if (stats.has_course_handout === false && (stats.pending_count || nodeMap.size)) {
        chips.push('<span class="kg-stat is-pending">No Course Handout uploaded yet</span>');
      }
      if (stats.cross_link_count !== undefined) {
        chips.push('<span class="kg-stat is-cross">Topic cross-links: <strong>' + stats.cross_link_count + '</strong></span>');
      }
      statsBar.innerHTML = chips.join('');
    }

    syncFilterOptions();
    renderStatsBar();
    renderCoverageWarning(coverageSlot, coverage);

    function resizeCanvas() {
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
      viewW = rect.width;
      viewH = rect.height;
      const targetW = Math.round(viewW * dpr);
      const targetH = Math.round(viewH * dpr);
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ensureLoop();
    }

    function screenToWorld(sx, sy) {
      return {
        x: (sx - viewW / 2 - cam.x) / cam.scale + WORLD_CX,
        y: (sy - viewH / 2 - cam.y) / cam.scale + WORLD_CY,
      };
    }

    function fitCamera(immediate = false) {
      if (!simNodes.length) {
        targetCam = { x: 0, y: 0, scale: 1 };
        if (immediate) cam = { ...targetCam };
        return;
      }
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (const sn of simNodes) {
        minX = Math.min(minX, sn.x - sn.radius - 28);
        maxX = Math.max(maxX, sn.x + sn.radius + 28);
        minY = Math.min(minY, sn.y - sn.radius - 24);
        maxY = Math.max(maxY, sn.y + sn.radius + 24);
      }
      const spanX = Math.max(180, maxX - minX);
      const spanY = Math.max(140, maxY - minY);
      const padX = isCompact ? 42 : 76;
      const padY = isCompact ? 38 : 66;
      const fitScale = Math.min(2.1, Math.max(0.35, Math.min((viewW - padX) / spanX, (viewH - padY) / spanY)));
      const cx = (minX + maxX) / 2;
      const cy = (minY + maxY) / 2;
      targetCam = {
        x: -(cx - WORLD_CX) * fitScale,
        y: -(cy - WORLD_CY) * fitScale,
        scale: fitScale,
      };
      panVel.x = 0;
      panVel.y = 0;
      if (immediate) cam = { ...targetCam };
      ensureLoop();
    }

    function flyToNode(id) {
      const sn = simNodeById.get(id);
      if (!sn) return;
      const targetScale = Math.max(cam.scale, isCompact ? 1.15 : 1.32);
      targetCam = {
        x: -(sn.x - WORLD_CX) * targetScale,
        y: -(sn.y - WORLD_CY) * targetScale,
        scale: Math.min(2.6, targetScale),
      };
      panVel.x = 0;
      panVel.y = 0;
      ensureLoop();
    }

    function zoomAt(factor, sx = viewW / 2, sy = viewH / 2) {
      const nextScale = Math.max(0.28, Math.min(4.5, targetCam.scale * factor));
      const wx = (sx - viewW / 2 - targetCam.x) / targetCam.scale + WORLD_CX;
      const wy = (sy - viewH / 2 - targetCam.y) / targetCam.scale + WORLD_CY;
      targetCam = {
        scale: nextScale,
        x: sx - viewW / 2 - (wx - WORLD_CX) * nextScale,
        y: sy - viewH / 2 - (wy - WORLD_CY) * nextScale,
      };
      panVel.x = 0;
      panVel.y = 0;
      ensureLoop();
    }

    function toggleFullscreen(forceState) {
      isFullscreen = typeof forceState === 'boolean' ? forceState : !isFullscreen;
      stage.classList.toggle('is-fullscreen', isFullscreen);
      if (fsBtn) {
        fsBtn.innerHTML = iconSvg(isFullscreen ? 'minimize' : 'maximize') || (isFullscreen ? '✕' : '⛶');
        fsBtn.title = isFullscreen ? 'Exit fullscreen' : 'Toggle fullscreen';
      }
      requestAnimationFrame(() => {
        resizeCanvas();
        fitCamera(false);
      });
    }

    function buildScopeFromNode(node) {
      const scope = {};
      if (node.id) scope.node_id = node.id;
      if (node.unit_number !== null && node.unit_number !== undefined) scope.unit_number = node.unit_number;
      if (node.source_id !== null && node.source_id !== undefined) scope.source_id = node.source_id;
      if (node.type === 'unit' && node.unit_number != null) {
        scope.label = 'Unit ' + node.unit_number + (node.unit_title ? ': ' + node.unit_title : '');
      } else {
        scope.label = node.label + (node.unit_number != null ? ' (Unit ' + node.unit_number + ')' : '');
      }
      return scope;
    }

    function showTooltip(node, clientX, clientY) {
      if (!node || !stage) return;
      const meta = nodeMeta(node.type, node.color);
      const rect = stage.getBoundingClientRect();
      const relX = clientX - rect.left;
      const relY = clientY - rect.top;
      const topicsHtml = node.topics && node.topics.length
        ? '<div class="tt-topics">' + node.topics.slice(0, 5).map(t => '<span>' + esc(t) + '</span>').join('') + '</div>'
        : '';
      const unitLine = node.unit_number != null
        ? 'Unit ' + node.unit_number + (node.unit_title ? ' · ' + node.unit_title : '')
        : (node.doc_type || '');
      const excerpt = node.preview ? (node.preview.length > 140 ? node.preview.slice(0, 140) + '…' : node.preview) : '';
      tooltip.innerHTML =
        '<div class="tt-head"><span class="tt-dot" style="background:' + esc(meta.color) + '"></span>' +
        nodeTypeIcon(node.type) +
        '<span class="tt-type">' + esc(meta.label) + '</span>' +
        (unitLine ? '<span class="tt-unit">' + esc(unitLine) + '</span>' : '') + '</div>' +
        '<strong class="tt-title">' + esc(node.label) + '</strong>' +
        (node.summary_tag ? '<div class="tt-summary">' + esc(node.summary_tag) + '</div>' : '') +
        topicsHtml +
        (excerpt ? '<p class="tt-preview">' + esc(excerpt) + '</p>' : '');
      tooltip.hidden = false;
      const left = Math.min(Math.max(10, relX + 14), Math.max(10, rect.width - 275));
      const top = Math.min(Math.max(10, relY + 14), Math.max(10, rect.height - 165));
      tooltip.style.left = left + 'px';
      tooltip.style.top = top + 'px';
    }

    function hideTooltip() {
      tooltip.hidden = true;
    }

    function renderInspector(node, connectedEdges) {
      if (!node) {
        inspector.innerHTML = '<div class="inspector-empty">Click any node in the graph to inspect its extracted content, tags, connected path, or scope your chat to it.</div>';
        return;
      }
      const meta = nodeMeta(node.type, node.color);
      const topicsHtml = node.topics && node.topics.length
        ? '<div class="insp-topics">' + node.topics.map(t => '<span class="insp-topic-chip">' + esc(t) + '</span>').join('') + '</div>'
        : '';
      const unitBadge = node.unit_number != null
        ? '<span class="insp-unit-pill">Unit ' + node.unit_number + (node.unit_title ? ' · ' + esc(node.unit_title) : '') + '</span>'
        : '';
      const metaInfo = [node.doc_type, node.loc].filter(Boolean).join(' · ');
      const connRows = connectedEdges.slice(0, 18).map(e => {
        const isOut = e.aId === node.id;
        const otherId = isOut ? e.bId : e.aId;
        const otherLabel = isOut ? e.b : e.a;
        const arrow = isOut ? '→' : '←';
        const badgeCls = e.style === 'dashed' ? 'is-dashed' : (e.rel === 'direct_pyq_fallback' ? 'is-fallback' : '');
        return '<div class="insp-edge-item ' + badgeCls + '">' +
          '<button type="button" class="insp-jump" data-jump-node="' + esc(otherId) + '">' +
          '<span class="insp-rel">' + arrow + ' ' + esc(e.rel.replace(/_/g, ' ')) + '</span> ' +
          '<strong>' + esc(otherLabel) + '</strong></button>' +
          (e.evidence ? '<button type="button" class="insp-ev-btn" data-open-ev="' + esc(e.evidence) + '" title="Inspect source passage">Passage</button>' : '') +
        '</div>';
      }).join('');

      inspector.innerHTML =
        '<div class="insp-header">' +
          '<span class="insp-badge" style="border-color:' + esc(meta.color) + ';color:' + esc(meta.color) + '"><i></i> ' + nodeTypeIcon(node.type) + ' ' + esc(meta.label) + '</span>' +
          unitBadge +
        '</div>' +
        '<h3 class="insp-title">' + esc(node.label) + '</h3>' +
        (metaInfo ? '<div class="insp-meta">' + esc(metaInfo) + '</div>' : '') +
        (node.summary_tag ? '<div class="insp-summary"><strong>Summary:</strong> ' + esc(node.summary_tag) + '</div>' : '') +
        topicsHtml +
        (node.preview ? '<div class="insp-preview">' + esc(node.preview) + '</div>' : '') +
        '<div class="insp-actions">' +
          (onScopeChat ? '<button type="button" class="primary insp-scope-btn">' + iconSvg('scope') + ' Scope chat to this node/unit</button>' : '') +
          (node.span_id ? '<button type="button" class="insp-reader-btn">' + iconSvg('eye') + ' Inspect source</button>' : '') +
          '<button type="button" class="insp-isolate-btn">' + (isIsolatedFocus ? 'Show full graph' : 'Isolate neighborhood') + '</button>' +
        '</div>' +
        '<details class="path-finder"><summary>Trace a connection</summary>' +
          '<label>Connect to <select class="path-target"><option value="">Choose a node</option></select></label>' +
          '<div class="path-result" aria-live="polite"></div></details>' +
        '<div class="insp-edges"><h4>Connected nodes (' + connectedEdges.length + ')</h4>' +
          (connRows || '<p class="desc">No visible connections under current filters.</p>') +
        '</div>';

      const finder = inspector.querySelector('.path-finder');
      const target = finder.querySelector('.path-target');
      finder.ontoggle = () => {
        if (!finder.open || target.options.length > 1) return;
        const choices = [...nodeMap.values()].filter(n => n.id !== node.id);
        choices.sort((a, b) => a.label.localeCompare(b.label));
        for (const n of choices) target.add(new Option(n.label, n.id));
      };
      target.onchange = () => {
        const output = finder.querySelector('.path-result');
        output.replaceChildren();
        if (!target.value) return;
        const path = shortestConnection(edges, node.id, target.value);
        if (!path) {
          output.textContent = 'No connection found in the loaded graph.';
          return;
        }
        const steps = document.createElement('ol');
        for (const edge of path) {
          const row = document.createElement('li');
          row.textContent = edge.a + ' → ' + edge.rel.replaceAll('_', ' ') + ' → ' + edge.b + ' ';
          if (edge.evidence) {
            const link = document.createElement('button');
            link.type = 'button';
            link.textContent = 'Open passage';
            link.onclick = () => openEvidence(edge.evidence);
            row.append(link);
          }
          steps.append(row);
        }
        output.append(steps);
      };
      const scopeBtn = inspector.querySelector('.insp-scope-btn');
      if (scopeBtn && onScopeChat) {
        scopeBtn.onclick = () => onScopeChat(buildScopeFromNode(node));
      }
      const readerBtn = inspector.querySelector('.insp-reader-btn');
      if (readerBtn && node.span_id) {
        readerBtn.onclick = () => openEvidence(node.span_id);
      }
      const isolateBtn = inspector.querySelector('.insp-isolate-btn');
      if (isolateBtn) {
        isolateBtn.onclick = () => {
          isIsolatedFocus = !isIsolatedFocus;
          update();
        };
      }
      inspector.querySelectorAll('[data-jump-node]').forEach(btn => {
        btn.onclick = () => focusNode(btn.dataset.jumpNode);
      });
      inspector.querySelectorAll('[data-open-ev]').forEach(btn => {
        btn.onclick = () => openEvidence(btn.dataset.openEv);
      });
    }

    function recomputeActiveNeighbors() {
      activeNeighborSet.clear();
      const activeId = hoveredId || selectedId;
      if (!activeId) return;
      activeNeighborSet.add(activeId);
      for (const se of simEdges) {
        if (se.a.id === activeId) activeNeighborSet.add(se.b.id);
        else if (se.b.id === activeId) activeNeighborSet.add(se.a.id);
      }
    }

    function updateHud() {
      if (!hud) return;
      const pct = Math.round(cam.scale * 100);
      hud.textContent = simNodes.length + ' nodes · ' + simEdges.length + ' links · ' + pct + '%';
    }

    function stepPhysics(dt) {
      if (!simNodes.length) return;
      const draggingId = pointerState?.mode === 'node' ? pointerState.nodeSim.id : null;
      if (draggingId) physicsEnergy = Math.max(physicsEnergy, 0.85);
      if (physicsEnergy < 0.002 && !draggingId) {
        physicsEnergy = 0;
        return;
      }

      const step = Math.min(dt, 0.033) * 60;
      const nCount = simNodes.length;

      // Pairwise soft repulsion (prevents nodes & labels from sticking together)
      for (let i = 0; i < nCount; i++) {
        const a = simNodes[i];
        for (let j = i + 1; j < nCount; j++) {
          const b = simNodes[j];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const d2 = dx * dx + dy * dy;
          const minDist = a.radius + b.radius + 54;
          const maxCheck = (minDist + 24) * (minDist + 24);
          if (d2 > maxCheck) continue;
          const d = Math.max(8, Math.sqrt(d2));
          if (d < minDist) {
            const push = ((minDist - d) / minDist) * 1.45 * step;
            const fx = (dx / d) * push;
            const fy = (dy / d) * push;
            if (a.id !== draggingId && !a.pinned) { a.vx += fx; a.vy += fy; }
            if (b.id !== draggingId && !b.pinned) { b.vx -= fx; b.vy -= fy; }
          }
        }
      }

      // Edge spring attraction (scaled by degree so hubs keep clean orbits)
      for (const se of simEdges) {
        const a = se.a, b = se.b;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const d = Math.max(1, Math.hypot(dx, dy));
        const rest = se.isDashed ? 220 : (118 + Math.min(90, (a.degree + b.degree) * 6));
        const k = se.isDashed ? 0.004 : 0.018;
        const f = (d - rest) * k * step;
        const fx = (dx / d) * f;
        const fy = (dy / d) * f;
        if (a.id !== draggingId && !a.pinned) { a.vx += fx; a.vy += fy; }
        if (b.id !== draggingId && !b.pinned) { b.vx -= fx; b.vy -= fy; }
      }

      // Anchor spring + damping
      let totalSpeed = 0;
      const damping = Math.pow(0.84, step);
      for (const sn of simNodes) {
        if (sn.id === draggingId || sn.pinned) {
          sn.vx = 0;
          sn.vy = 0;
          continue;
        }
        const anchorPull = draggingId ? 0.018 : 0.045;
        sn.vx += (sn.anchorX - sn.x) * anchorPull * step;
        sn.vy += (sn.anchorY - sn.y) * anchorPull * step;
        sn.vx *= damping;
        sn.vy *= damping;
        sn.x += sn.vx * step;
        sn.y += sn.vy * step;
        totalSpeed += Math.abs(sn.vx) + Math.abs(sn.vy);
      }

      physicsEnergy = draggingId
        ? 0.9
        : Math.max(0, Math.min(1, totalSpeed / Math.max(1, nCount * 2.5)));
    }

    function stepCamera(dt) {
      const factor = 1 - Math.pow(0.001, dt);
      if (pointerState?.mode === 'pan') {
        cam.x = targetCam.x;
        cam.y = targetCam.y;
        cam.scale = targetCam.scale;
      } else {
        if (Math.abs(panVel.x) > 0.08 || Math.abs(panVel.y) > 0.08) {
          targetCam.x += panVel.x;
          targetCam.y += panVel.y;
          const decay = Math.pow(0.90, dt * 60);
          panVel.x *= decay;
          panVel.y *= decay;
        } else {
          panVel.x = 0;
          panVel.y = 0;
        }
        cam.x += (targetCam.x - cam.x) * factor;
        cam.y += (targetCam.y - cam.y) * factor;
        cam.scale += (targetCam.scale - cam.scale) * factor;
        if (Math.abs(targetCam.x - cam.x) <= 0.25) cam.x = targetCam.x;
        if (Math.abs(targetCam.y - cam.y) <= 0.25) cam.y = targetCam.y;
        if (Math.abs(targetCam.scale - cam.scale) <= 0.0005) cam.scale = targetCam.scale;
      }
    }

    function drawArrowhead(ctx, x1, y1, x2, y2, rTarget, color, alpha) {
      const dx = x2 - x1;
      const dy = y2 - y1;
      const len = Math.hypot(dx, dy);
      if (len < rTarget + 10) return;
      const ux = dx / len;
      const uy = dy / len;
      const tipX = x2 - ux * (rTarget + 3.5);
      const tipY = y2 - uy * (rTarget + 3.5);
      const size = 6.5;
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.moveTo(tipX, tipY);
      ctx.lineTo(tipX - ux * size - uy * (size * 0.48), tipY - uy * size + ux * (size * 0.48));
      ctx.lineTo(tipX - ux * size + uy * (size * 0.48), tipY - uy * size - ux * (size * 0.48));
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }

    function renderFrame(now) {
      if (!root.isConnected || !currentView() || document.hidden) {
        rafId = null;
        canvas.dataset.rafActive = '0';
        return;
      }

      const dt = Math.min(0.05, Math.max(0.001, (now - lastSimTime) / 1000));
      lastSimTime = now;
      const tSec = now / 1000;
      framesRendered += 1;

      stepPhysics(dt);
      stepCamera(dt);

      const isLight = document.documentElement.getAttribute('data-theme') === 'light';
      const activeId = hoveredId || selectedId;
      const hasSpotlight = Boolean(activeId);
      let maxAlphaDelta = 0;

      ctx.clearRect(0, 0, viewW, viewH);
      ctx.save();
      ctx.translate(viewW / 2 + cam.x, viewH / 2 + cam.y);
      ctx.scale(cam.scale, cam.scale);
      ctx.translate(-WORLD_CX, -WORLD_CY);

      // 1. Draw edges
      for (const se of simEdges) {
        const isConnected = !hasSpotlight || se.a.id === activeId || se.b.id === activeId;
        const targetAlpha = hasSpotlight ? (isConnected ? 0.94 : 0.14) : (se.isDashed ? 0.62 : 0.72);
        const dAlpha = targetAlpha - se.alpha;
        if (Math.abs(dAlpha) <= 0.004) se.alpha = targetAlpha;
        else {
          se.alpha += dAlpha * 0.18;
          maxAlphaDelta = Math.max(maxAlphaDelta, Math.abs(targetAlpha - se.alpha));
        }

        const isTopicLink = se.edge.rel === 'tests_topic';
        const baseColor = se.isFallback
          ? '#c084fc'
          : isTopicLink
            ? '#f59e0b'
            : se.isDashed
              ? '#38bdf8'
              : (isLight ? '#64748b' : '#475569');
        const activeColor = se.isFallback ? '#e879f9' : (isTopicLink ? '#fbbf24' : (se.isDashed ? '#7dd3fc' : (isLight ? '#1e293b' : '#cbd5e1')));
        const strokeColor = (hasSpotlight && isConnected) ? activeColor : baseColor;
        const lineW = se.isDashed
          ? (isConnected && hasSpotlight ? 1.9 : 1.35)
          : Math.min(3.6, (isConnected && hasSpotlight ? 1.9 : 1.35) + Math.log2(se.edge.support_count || 1) * 0.65);

        ctx.save();
        ctx.globalAlpha = se.alpha;
        ctx.strokeStyle = strokeColor;
        ctx.lineWidth = lineW;

        if (se.isDashed || se.edge.is_inferred) {
          ctx.setLineDash([6, 5]);
        } else {
          ctx.setLineDash([]);
        }

        if (se.isFallback && (!hasSpotlight || isConnected)) {
          ctx.shadowColor = 'rgba(192, 132, 252, 0.55)';
          ctx.shadowBlur = 8;
        }

        ctx.beginPath();
        ctx.moveTo(se.a.x, se.a.y);
        ctx.lineTo(se.b.x, se.b.y);
        ctx.stroke();
        ctx.restore();

        if (!se.isDashed && se.alpha > 0.22) {
          drawArrowhead(ctx, se.a.x, se.a.y, se.b.x, se.b.y, se.b.radius, strokeColor, se.alpha);
        }
      }

      // 2. Draw nodes
      const nodeStrokeDefault = isLight ? '#ffffff' : '#0f172a';
      for (const sn of simNodes) {
        const isSelfHovered = sn.id === hoveredId;
        const isSelfSelected = sn.id === selectedId;
        const isNeighbor = hasSpotlight && activeNeighborSet.has(sn.id);
        const targetAlpha = hasSpotlight ? (isNeighbor ? 1.0 : 0.18) : 1.0;
        const nDelta = targetAlpha - sn.alpha;
        if (Math.abs(nDelta) <= 0.004) sn.alpha = targetAlpha;
        else {
          sn.alpha += nDelta * 0.2;
          maxAlphaDelta = Math.max(maxAlphaDelta, Math.abs(targetAlpha - sn.alpha));
        }

        const r = sn.radius * (isSelfHovered ? 1.16 : isSelfSelected ? 1.12 : 1.0);
        const color = sn.meta.color;

        ctx.save();
        ctx.globalAlpha = sn.alpha;

        // Obsidian halo for hovered, selected, or center node
        if (isSelfHovered || isSelfSelected || sn.node.is_center) {
          const haloR = r + (isSelfHovered ? 9 : isSelfSelected ? 8 : 6);
          ctx.save();
          ctx.fillStyle = hexToRgba(color, isSelfHovered ? 0.28 : isSelfSelected ? 0.24 : 0.16);
          ctx.beginPath();
          ctx.arc(sn.x, sn.y, haloR, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }

        ctx.fillStyle = color;
        ctx.strokeStyle = (isSelfSelected || isSelfHovered) ? '#fffbeb' : (sn.node.is_center ? '#fef3c7' : nodeStrokeDefault);
        ctx.lineWidth = (isSelfSelected || isSelfHovered) ? 2.6 : (sn.node.is_center ? 2.2 : 1.6);

        if (sn.node.is_center || sn.meta.shape === 'hex') {
          ctx.beginPath();
          for (let k = 0; k < 6; k++) {
            const ang = (Math.PI / 3) * k - Math.PI / 6;
            const hx = sn.x + r * Math.cos(ang);
            const hy = sn.y + r * Math.sin(ang);
            if (k === 0) ctx.moveTo(hx, hy);
            else ctx.lineTo(hx, hy);
          }
          ctx.closePath();
          ctx.fill();
          ctx.stroke();
        } else if (sn.meta.shape === 'rect') {
          const size = r * 1.82;
          drawRoundedRectPath(ctx, sn.x - size / 2, sn.y - size / 2, size, size, 4);
          ctx.fill();
          ctx.stroke();
        } else if (sn.meta.shape === 'diamond') {
          ctx.beginPath();
          ctx.moveTo(sn.x, sn.y - r * 1.15);
          ctx.lineTo(sn.x + r * 1.15, sn.y);
          ctx.lineTo(sn.x, sn.y + r * 1.15);
          ctx.lineTo(sn.x - r * 1.15, sn.y);
          ctx.closePath();
          ctx.fill();
          ctx.save();
          ctx.setLineDash([3, 2]);
          ctx.strokeStyle = '#cbd5e1';
          ctx.stroke();
          ctx.restore();
        } else {
          ctx.beginPath();
          ctx.arc(sn.x, sn.y, r, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }
        ctx.restore();
      }

      // 3. Draw collision-avoided labels (priority: hovered/selected > center/units > neighbors > rest)
      const labelPriority = [...simNodes].sort((a, b) => {
        const score = sn => {
          if (sn.id === hoveredId) return 8;
          if (sn.id === selectedId) return 7;
          if (activeNeighborSet.has(sn.id)) return 6;
          if (sn.node.is_center) return 5;
          if (sn.node.type === 'unit' || sn.node.type === 'pending_cluster') return 4;
          if (sn.node.type === 'unit_ppt' || sn.node.type === 'pyq_paper' || sn.node.type === 'source') return 3;
          return 1;
        };
        const diff = score(b) - score(a);
        if (diff !== 0) return diff;
        return b.degree - a.degree;
      });

      const placedLabelBoxes = [];
      ctx.font = '500 11px Inter, system-ui, -apple-system, sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';

      for (const sn of labelPriority) {
        if (sn.alpha < 0.25) continue;
        const maxLen = isCompact ? 18 : 25;
        const textStr = sn.node.label.length > maxLen ? sn.node.label.slice(0, maxLen - 1) + '…' : sn.node.label;
        const textW = ctx.measureText(textStr).width;
        const boxW = textW + 10;
        const boxH = 16;
        const ly = sn.y + sn.radius + 11;
        const box = { x1: sn.x - boxW / 2, x2: sn.x + boxW / 2, y1: ly - boxH / 2, y2: ly + boxH / 2 };

        const mustShow = sn.id === hoveredId || sn.id === selectedId || sn.node.is_center || sn.node.type === 'unit';
        const overlaps = placedLabelBoxes.some(b => !(box.x2 < b.x1 || box.x1 > b.x2 || box.y2 < b.y1 || box.y1 > b.y2));
        if (overlaps && !mustShow) continue;
        placedLabelBoxes.push(box);

        ctx.save();
        ctx.globalAlpha = sn.alpha;
        if (sn.id === hoveredId || sn.id === selectedId) {
          ctx.fillStyle = isLight ? 'rgba(255,255,255,0.92)' : 'rgba(15,23,42,0.9)';
          drawRoundedRectPath(ctx, box.x1, box.y1, boxW, boxH, 5);
          ctx.fill();
        }
        ctx.fillStyle = (sn.id === hoveredId || sn.id === selectedId)
          ? (isLight ? '#0f172a' : '#f8fafc')
          : (isLight ? '#334155' : '#cbd5e1');
        ctx.fillText(textStr, sn.x, ly);
        ctx.restore();
      }

      ctx.restore();
      updateHud();
      const cameraMoving =
        Math.abs(panVel.x) > 0.08 ||
        Math.abs(panVel.y) > 0.08 ||
        Math.abs(targetCam.x - cam.x) > 0.25 ||
        Math.abs(targetCam.y - cam.y) > 0.25 ||
        Math.abs(targetCam.scale - cam.scale) > 0.0005;
      const dragging = pointerState?.mode === 'node' || pointerState?.mode === 'pan';
      if (physicsEnergy >= 0.002 || cameraMoving || dragging || maxAlphaDelta > 0.004) {
        canvas.dataset.rafActive = '1';
        rafId = requestAnimationFrame(renderFrame);
      } else {
        rafId = null;
        canvas.dataset.rafActive = '0';
      }
      global.__folioGraphLoopStats = {
        get rafActive() { return rafId !== null; },
        get framesRendered() { return framesRendered; },
      };
    }

    function ensureLoop() {
      if (rafId !== null) return;
      if (!root.isConnected || !currentView() || document.hidden) return;
      lastSimTime = performance.now();
      canvas.dataset.rafActive = '1';
      rafId = requestAnimationFrame(renderFrame);
    }

    function hitTestNode(clientX, clientY) {
      const rect = canvas.getBoundingClientRect();
      const sx = clientX - rect.left;
      const sy = clientY - rect.top;
      const w = screenToWorld(sx, sy);
      const pad = 7 / Math.max(0.4, cam.scale);
      for (let i = simNodes.length - 1; i >= 0; i--) {
        const sn = simNodes[i];
        if (Math.hypot(w.x - sn.x, w.y - sn.y) <= sn.radius + pad) {
          return sn;
        }
      }
      return null;
    }

    function update() {
      const term = search.value.trim().toLowerCase();
      const typeFilter = nodeTypeSel.value;
      const unitFilter = unitSel.value;
      const relFilter = relation.value;

      function nodeMatchesFilters(n) {
        if (!n) return true;
        if (typeFilter && n.type !== typeFilter) return false;
        if (unitFilter === 'pending') {
          if (n.type !== 'pending_cluster' && n.unit_number !== null) return false;
        } else if (unitFilter) {
          if (String(n.unit_number) !== unitFilter && n.type !== 'course_handout') return false;
        }
        return true;
      }

      const filtered = edges.filter(e => {
        if (relFilter && e.rel !== relFilter) return false;
        const nA = nodeMap.get(e.aId), nB = nodeMap.get(e.bId);
        if (typeFilter || unitFilter) {
          const matchA = nodeMatchesFilters(nA), matchB = nodeMatchesFilters(nB);
          if (typeFilter && !matchA && !matchB) return false;
          if (unitFilter) {
            if (e.style === 'dashed') {
              if (!matchA && !matchB) return false;
            } else if (!matchA || !matchB) {
              return false;
            }
          }
        }
        if (term) {
          const hitA = e.a.toLowerCase().includes(term) || (nA?.summary_tag || '').toLowerCase().includes(term) || (nA?.topics || []).some(t => t.toLowerCase().includes(term));
          const hitB = e.b.toLowerCase().includes(term) || (nB?.summary_tag || '').toLowerCase().includes(term) || (nB?.topics || []).some(t => t.toLowerCase().includes(term));
          if (!hitA && !hitB) return false;
        }
        return true;
      });

      const degrees = new Map();
      for (const e of filtered) {
        const weight = e.support_count || 1;
        degrees.set(e.aId, (degrees.get(e.aId) || 0) + weight);
        degrees.set(e.bId, (degrees.get(e.bId) || 0) + weight);
      }

      for (const [id, n] of nodeMap) {
        if (!degrees.has(id) && nodeMatchesFilters(n)) {
          if (!term || n.label.toLowerCase().includes(term) || (n.summary_tag || '').toLowerCase().includes(term)) {
            if (!relFilter) degrees.set(id, n.is_center ? 2 : 0.5);
          }
        }
      }

      const pickerNodes = [...nodeMap.values()].sort((a, b) =>
        a.label.localeCompare(b.label) || a.type.localeCompare(b.type)
      );
      const labelCounts = new Map();
      for (const node of pickerNodes) {
        const key = node.label.toLowerCase();
        labelCounts.set(key, (labelCounts.get(key) || 0) + 1);
      }
      picker.replaceChildren(new Option('Workspace overview', ''));
      for (const node of pickerNodes) {
        const hasSameName = (labelCounts.get(node.label.toLowerCase()) || 0) > 1;
        let display = node.label;
        if (node.type === 'source' || hasSameName || ACADEMIC_TYPES.has(node.type)) {
          display += ' [' + nodeMeta(node.type).label + ']';
        }
        picker.add(new Option(display, node.id));
      }
      picker.value = selectedId || '';
      resetBtn.hidden = selectedId === null && !term && !relFilter && !typeFilter && !unitFilter && !isIsolatedFocus;

      const selectedNode = selectedId ? nodeMap.get(selectedId) : null;
      const connectedEdges = selectedId
        ? filtered.filter(e =>
            e.aId === selectedId ||
            e.bId === selectedId ||
            (selectedNode?.type === 'source' && selectedNode.source_id != null && e.s === selectedNode.source_id)
          )
        : filtered;

      const activePoolEdges = (selectedId && isIsolatedFocus) ? connectedEdges : filtered;
      const eligible = new Set(activePoolEdges.flatMap(e => [e.aId, e.bId]));
      if (selectedId && nodeMap.has(selectedId)) eligible.add(selectedId);
      if (!isIsolatedFocus) {
        for (const id of degrees.keys()) eligible.add(id);
      }

      const rankedIds = [...eligible].sort((a, b) => {
        const nA = nodeMap.get(a), nB = nodeMap.get(b);
        const tierDiff = (nA?.is_center ? 0 : nodeMeta(nA?.type).tier) - (nB?.is_center ? 0 : nodeMeta(nB?.type).tier);
        if (tierDiff !== 0) return tierDiff;
        const degDiff = (degrees.get(b) || 0) - (degrees.get(a) || 0);
        if (degDiff !== 0) return degDiff;
        return (nA?.label || a).localeCompare(nB?.label || b);
      });

      if (selectedId && eligible.has(selectedId)) {
        const idx = rankedIds.indexOf(selectedId);
        if (idx > 0) {
          rankedIds.splice(idx, 1);
          rankedIds.unshift(selectedId);
        }
      }

      const visibleIds = rankedIds.slice(0, nodeLimit);
      const visibleSet = new Set(visibleIds);
      const shown = activePoolEdges.filter(e => visibleSet.has(e.aId) && visibleSet.has(e.bId));
      const points = graphLayout(visibleIds, shown, nodeMap);

      const prevSimMap = simNodeById;
      simNodes = [];
      simNodeById = new Map();

      for (const id of visibleIds) {
        const node = nodeMap.get(id) || { id, label: id, type: 'entity', color: '#d8a56d' };
        const p = points.get(id);
        if (!p) continue;
        const meta = nodeMeta(node.type, node.color);
        const deg = degrees.get(id) || 1;
        const radius = (node.is_center || meta.shape === 'hex')
          ? 16.5
          : node.type === 'unit'
            ? 12.5
            : (meta.shape === 'rect' ? 9.5 : Math.min(11.5, 5.8 + Math.sqrt(deg) * 1.15));
        const prev = prevSimMap.get(id);
        const sn = {
          id,
          node,
          meta,
          x: prev ? prev.x : p.x,
          y: prev ? prev.y : p.y,
          vx: prev ? prev.vx : 0,
          vy: prev ? prev.vy : 0,
          anchorX: p.anchorX ?? p.x,
          anchorY: p.anchorY ?? p.y,
          pinned: Boolean(p.pinned),
          radius,
          degree: deg,
          alpha: prev ? prev.alpha : 1,
        };
        simNodes.push(sn);
        simNodeById.set(id, sn);
      }

      simEdges = [];
      shown.forEach((edge, idx) => {
        const a = simNodeById.get(edge.aId);
        const b = simNodeById.get(edge.bId);
        if (!a || !b) return;
        simEdges.push({
          edge,
          a,
          b,
          isDashed: edge.style === 'dashed',
          isFallback: edge.rel === 'direct_pyq_fallback',
          phase: (idx * 0.27) % 1,
          alpha: 0.75,
        });
      });

      const prevSet = new Set(prevSimMap.keys());
      const sameTopology = prevSet.size === visibleIds.length && visibleIds.every(id => prevSet.has(id));
      physicsEnergy = sameTopology ? 0 : 0.65;
      recomputeActiveNeighbors();
      renderInspector(selectedNode, connectedEdges);

      const totalLoaded = connectedEdges.length;
      const totalSupport = connectedEdges.reduce((sum, e) => sum + (e.support_count || 1), 0);
      find('.graph-count').textContent =
        visibleIds.length + ' of ' + eligible.size + ' nodes · ' +
        totalLoaded + ' connections (' + totalSupport + ' support links)' +
        (truncated ? ' · Partial slice shown; click nodes or filter to expand.' : '');

      const list = find('.graph-records');
      if (list) {
        list.replaceChildren();
        if (!connectedEdges.length) {
          list.textContent = 'No connections match these filters.';
        }
        for (const edge of connectedEdges.slice(0, 120)) {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'graph-record' + (edge.style === 'dashed' ? ' is-dashed' : '');
          const title = document.createElement('strong');
          const labelSpan = document.createElement('span');
          labelSpan.textContent = edge.a + ' → ' + edge.rel + ' → ' + edge.b;
          title.append(labelSpan);
          if (edge.rel === 'direct_pyq_fallback') {
            const fb = document.createElement('span');
            fb.className = 'support-badge is-fallback';
            fb.textContent = 'Fallback';
            title.append(fb);
          } else if (edge.style === 'dashed') {
            const cl = document.createElement('span');
            cl.className = 'support-badge is-dashed';
            cl.textContent = 'Cross-link';
            title.append(cl);
          } else if (edge.support_count > 1) {
            const badge = document.createElement('span');
            badge.className = 'support-badge';
            badge.textContent = edge.support_count + '×';
            title.append(badge);
          }
          const metaLine = document.createElement('small');
          const topicStr = edge.shared_topics?.length ? ' · topics: ' + edge.shared_topics.join(', ') : '';
          metaLine.textContent = [edge.name, edge.loc].filter(Boolean).join(' · ') + topicStr;
          button.append(title, metaLine);
          if (edge.evidence) {
            button.onclick = () => openEvidence(edge.evidence);
          } else {
            button.onclick = () => focusNode(edge.aId);
          }
          list.append(button);
        }
      }

      resizeCanvas();
      if (selectedId && simNodeById.has(selectedId)) {
        flyToNode(selectedId);
      } else {
        fitCamera(false);
      }
      ensureLoop();
    }

    async function focusNode(id) {
      if (!id) {
        await resetToOverview(false);
        return;
      }
      const node = nodeMap.get(id);
      if (!node) return;
      selectedId = node.id;
      update();
      if (!searchWorkspace) return;

      if (!truncated && overviewSnapshot.edges.length < 180) return;

      const reqId = ++version;
      clearTimeout(timer);
      const active = () => reqId === version && root.isConnected && currentView();
      find('.graph-count').textContent = 'Loading neighborhood for ' + node.label + '…';
      try {
        const extra = node.type === 'source' && node.source_id != null
          ? { source: node.source_id, node: node.label, node_type: 'source' }
          : ACADEMIC_TYPES.has(node.type)
            ? { node_id: node.id }
            : { node_id: node.id, node: node.label, node_type: node.type };
        const result = await searchWorkspace(node.label.slice(0, 250), relation.value, extra);
        if (!active()) return;
        const fetched = normalizeGraphPayload(result);
        for (const [k, v] of fetched.nodeMap) {
          if (!nodeMap.has(k)) nodeMap.set(k, v);
        }
        const existingEdgeIds = new Set(edges.map(e => e.aId + '|' + e.rel + '|' + e.bId));
        for (const e of fetched.edges) {
          const key = e.aId + '|' + e.rel + '|' + e.bId;
          if (!existingEdgeIds.has(key)) {
            existingEdgeIds.add(key);
            edges.push(e);
          }
        }
        syncFilterOptions();
        if (fetched.coverage) {
          coverage = fetched.coverage;
          renderCoverageWarning(coverageSlot, coverage);
        }
        update();
      } catch (_) {
        if (active()) find('.graph-count').textContent = 'Neighborhood fetch failed. Showing loaded edges.';
      }
    }

    async function resetToOverview(clearFilters) {
      selectedId = null;
      hoveredId = null;
      isIsolatedFocus = false;
      hideTooltip();
      if (clearFilters) {
        search.value = '';
        relation.value = '';
        nodeTypeSel.value = '';
        unitSel.value = '';
      }
      clearTimeout(timer);
      nodeMap = new Map(overviewSnapshot.nodeMap);
      edges = [...overviewSnapshot.edges];
      stats = overviewSnapshot.stats;
      coverage = overviewSnapshot.coverage;
      truncated = overviewSnapshot.truncated;
      totalEdges = overviewSnapshot.totalEdges;
      update();

      if (!searchWorkspace) return;
      const reqId = ++version;
      const active = () => reqId === version && root.isConnected && currentView();
      try {
        const typeVal = nodeTypeSel.value || (unitSel.value === 'pending' ? 'pending_cluster' : '');
        const unitVal = unitSel.value === 'pending' ? '' : unitSel.value;
        const result = await searchWorkspace(search.value.trim(), relation.value, {
          node_type: typeVal,
          unit: unitVal,
        });
        if (!active()) return;
        const fresh = normalizeGraphPayload(result);
        nodeMap = fresh.nodeMap;
        edges = fresh.edges;
        stats = fresh.stats || stats;
        coverage = fresh.coverage || coverage;
        truncated = fresh.truncated;
        totalEdges = fresh.totalEdges;
        overviewSnapshot = { nodeMap: new Map(nodeMap), edges: [...edges], stats, coverage, truncated, totalEdges };
        syncFilterOptions();
        renderStatsBar();
        renderCoverageWarning(coverageSlot, coverage);
        update();
      } catch (_) {}
    }

    picker.onchange = () => {
      if (!picker.value) {
        resetToOverview(false);
      } else {
        isIsolatedFocus = true;
        focusNode(picker.value);
      }
    };
    resetBtn.onclick = () => resetToOverview(true);
    if (relinkBtn && onRelink) {
      relinkBtn.onclick = async () => {
        relinkBtn.disabled = true;
        relinkBtn.textContent = 'Relinking…';
        try {
          await onRelink();
        } finally {
          relinkBtn.disabled = false;
          relinkBtn.innerHTML = (iconSvg('refresh') || '↻') + ' Relink';
        }
      };
    }

    function changeFilters() {
      selectedId = null;
      isIsolatedFocus = false;
      update();
      if (!searchWorkspace) return;
      const request = ++version;
      const term = search.value.trim();
      const filter = relation.value;
      const typeVal = nodeTypeSel.value || (unitSel.value === 'pending' ? 'pending_cluster' : '');
      const unitVal = unitSel.value === 'pending' ? '' : unitSel.value;
      clearTimeout(timer);
      const active = () => request === version && root.isConnected && currentView();
      timer = setTimeout(async () => {
        if (!active()) return;
        try {
          const result = await searchWorkspace(term, filter, { node_type: typeVal, unit: unitVal });
          if (!active()) return;
          const fresh = normalizeGraphPayload(result);
          nodeMap = fresh.nodeMap;
          edges = fresh.edges;
          stats = fresh.stats || stats;
          coverage = fresh.coverage || coverage;
          truncated = fresh.truncated;
          totalEdges = fresh.totalEdges;
          syncFilterOptions();
          renderStatsBar();
          renderCoverageWarning(coverageSlot, coverage);
          update();
        } catch (_) {}
      }, 180);
    }

    search.oninput = changeFilters;
    relation.onchange = changeFilters;
    nodeTypeSel.onchange = changeFilters;
    unitSel.onchange = changeFilters;

    find('[data-action="fit"]').onclick = () => fitCamera(false);
    find('[data-action="out"]').onclick = () => zoomAt(0.8);
    find('[data-action="in"]').onclick = () => zoomAt(1.25);
    if (fsBtn) fsBtn.onclick = () => toggleFullscreen();

    canvas.addEventListener('wheel', e => {
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const sx = e.clientX - rect.left;
      const sy = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.14 : 0.88;
      zoomAt(factor, sx, sy);
    }, { passive: false });

    canvas.onpointerdown = e => {
      if (e.button !== 0) return;
      const hit = hitTestNode(e.clientX, e.clientY);
      panVel.x = 0;
      panVel.y = 0;
      if (hit) {
        pointerState = {
          mode: 'node-pending',
          pointerId: e.pointerId,
          nodeSim: hit,
          startX: e.clientX,
          startY: e.clientY,
          lastX: e.clientX,
          lastY: e.clientY,
          moved: false,
        };
      } else {
        pointerState = {
          mode: 'pan',
          pointerId: e.pointerId,
          startX: e.clientX,
          startY: e.clientY,
          lastX: e.clientX,
          lastY: e.clientY,
          moved: false,
        };
      }
      canvas.setPointerCapture(e.pointerId);
    };

    canvas.onpointermove = e => {
      if (pointerState && pointerState.pointerId === e.pointerId) {
        const dx = e.clientX - pointerState.lastX;
        const dy = e.clientY - pointerState.lastY;
        if (Math.hypot(e.clientX - pointerState.startX, e.clientY - pointerState.startY) > 5) {
          pointerState.moved = true;
          if (pointerState.mode === 'node-pending') {
            pointerState.mode = 'node';
          }
        }
        pointerState.lastX = e.clientX;
        pointerState.lastY = e.clientY;

        if (pointerState.mode === 'node') {
          const rect = canvas.getBoundingClientRect();
          const w = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
          pointerState.nodeSim.x = w.x;
          pointerState.nodeSim.y = w.y;
          pointerState.nodeSim.anchorX = w.x;
          pointerState.nodeSim.anchorY = w.y;
          pointerState.nodeSim.vx = 0;
          pointerState.nodeSim.vy = 0;
          physicsEnergy = 0.7;
          hideTooltip();
          ensureLoop();
        } else if (pointerState.mode === 'pan') {
          targetCam.x += dx;
          targetCam.y += dy;
          cam.x = targetCam.x;
          cam.y = targetCam.y;
          panVel.x = dx * 0.85;
          panVel.y = dy * 0.85;
          ensureLoop();
        }
        return;
      }

      const hit = hitTestNode(e.clientX, e.clientY);
      const nextHover = hit ? hit.id : null;
      if (nextHover !== hoveredId) {
        hoveredId = nextHover;
        recomputeActiveNeighbors();
        canvas.style.cursor = hoveredId ? 'pointer' : 'grab';
        ensureLoop();
      }
      if (hit) {
        showTooltip(hit.node, e.clientX, e.clientY);
      } else {
        hideTooltip();
      }
    };

    const endPointer = e => {
      if (!pointerState || pointerState.pointerId !== e.pointerId) return;
      const wasClick = !pointerState.moved;
      const clickedNode = pointerState.nodeSim;
      pointerState = null;
      if (wasClick) {
        if (clickedNode) {
          focusNode(clickedNode.id);
        } else if (selectedId) {
          selectedId = null;
          recomputeActiveNeighbors();
          renderInspector(null, []);
          ensureLoop();
        }
      } else {
        ensureLoop();
      }
    };

    canvas.onpointerup = endPointer;
    canvas.onlostpointercapture = () => { pointerState = null; ensureLoop(); };
    canvas.onpointerleave = () => {
      if (!pointerState) {
        if (hoveredId !== null) {
          hoveredId = null;
          recomputeActiveNeighbors();
          ensureLoop();
        }
        hideTooltip();
      }
    };

    canvas.onkeydown = e => {
      if (!simNodes.length) return;
      const ordered = [...simNodes].sort((a, b) => a.node.label.localeCompare(b.node.label) || a.id.localeCompare(b.id));
      const curIdx = selectedId ? ordered.findIndex(sn => sn.id === selectedId) : -1;
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown' || e.key === ']') {
        e.preventDefault();
        const next = ordered[(curIdx + 1) % ordered.length];
        if (next) focusNode(next.id);
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp' || e.key === '[') {
        e.preventDefault();
        const prev = ordered[(curIdx <= 0 ? ordered.length - 1 : curIdx - 1)];
        if (prev) focusNode(prev.id);
      } else if (e.key === '+' || e.key === '=') {
        e.preventDefault();
        zoomAt(1.25);
      } else if (e.key === '-' || e.key === '_') {
        e.preventDefault();
        zoomAt(0.8);
      } else if (e.key === '0') {
        e.preventDefault();
        fitCamera(false);
      } else if (e.key === 'Enter' || e.key === ' ') {
        if (selectedId) {
          e.preventDefault();
          isIsolatedFocus = !isIsolatedFocus;
          update();
        }
      } else if (e.key === 'Escape') {
        if (selectedId || isFullscreen) {
          e.preventDefault();
          if (selectedId) {
            selectedId = null;
            isIsolatedFocus = false;
            update();
          }
          if (isFullscreen) toggleFullscreen(false);
        }
      }
    };

    const onKeyDown = e => {
      if (!root.isConnected || !currentView()) return;
      if (e.key === 'Escape' && isFullscreen) {
        e.preventDefault();
        toggleFullscreen(false);
      }
    };
    const onVisibility = () => {
      if (!document.hidden && root.isConnected && currentView()) {
        ensureLoop();
      }
    };

    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('visibilitychange', onVisibility);

    let ro = null;
    function dispose() {
      version++;
      clearTimeout(timer);
      if (rafId !== null) cancelAnimationFrame(rafId);
      rafId = null;
      if (ro) ro.disconnect();
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('visibilitychange', onVisibility);
    }
    if (typeof ResizeObserver === 'function') {
      ro = new ResizeObserver(() => {
        if (!root.isConnected) dispose();
        else resizeCanvas();
      });
      ro.observe(stage);
    }

    update();
    fitCamera(true);
    return dispose;
  }

  global.shortestConnection = shortestConnection;
  global.mountGraph = mountGraph;
  global.graphLayout = graphLayout;
})(window);

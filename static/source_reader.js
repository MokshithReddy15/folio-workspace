function readerIcon(name, cls) {
  return (window.FolioIcons && typeof window.FolioIcons.svg === 'function')
    ? window.FolioIcons.svg(name, cls)
    : '';
}

function browsePassages(sourceId, sourceName, metaText = '') {
  const endpoint = path('source/' + sourceId + '/passages');
  const dialog = document.createElement('dialog');
  dialog.className = 'passages-dialog';
  dialog.setAttribute('aria-labelledby', 'passage-title');
  dialog.innerHTML = `
    <div class="dialogbar">
      <div class="dialogbar-title">${readerIcon('book')} <h2 id="passage-title"></h2></div>
      <button type="button" data-close>${readerIcon('close')} <span>Close</span></button>
    </div>
    <small data-meta></small>
    <form><label class="field">Search indexed text or location<input type="search" maxlength="200" placeholder="Search passages…"></label>
      <button>${readerIcon('search')} <span>Search</span></button></form>
    <p role="status"></p><div data-results class="passage-results"></div><button type="button" data-more hidden>Load more</button>`;
  const title = dialog.querySelector('h2');
  title.textContent = sourceName;
  const meta = dialog.querySelector('[data-meta]');
  meta.textContent = metaText || '';
  meta.hidden = !metaText;
  const input = dialog.querySelector('input');
  const results = dialog.querySelector('[data-results]');
  const status = dialog.querySelector('[role=status]');
  const more = dialog.querySelector('[data-more]');
  const form = dialog.querySelector('form');
  let generation = 0, after = null, query = '';
  async function load(reset) {
    const generationId = ++generation;
    if (reset) {
      query = input.value.trim();
      after = null;
      results.replaceChildren();
    }
    more.hidden = true;
    status.textContent = 'Loading passages…';
    const params = new URLSearchParams({ q: query, after: String(after || 0) });
    try {
      const response = await api(endpoint + '?' + params);
      if (!dialog.open || generationId !== generation) return;
      let idx = 0;
      for (const passage of response.items) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'eitem passage-reveal';
        button.style.animationDelay = Math.min(idx * 24, 240) + 'ms';
        idx++;
        const head = document.createElement('div');
        head.className = 'passage-item-head';
        head.innerHTML = readerIcon('file');
        const loc = document.createElement('strong');
        loc.textContent = passage.loc;
        head.append(loc);
        const excerpt = document.createElement('span');
        const preview = passage.preview || '';
        const formatted = passage.display_preview || preview;
        excerpt.innerHTML = (query && typeof window.FolioMarkdownMath.highlightPassage === 'function')
          ? window.FolioMarkdownMath.highlightPassage(formatted, query)
          : window.FolioMarkdownMath.renderPassage(formatted);
        if (preview.length >= 240) excerpt.append('…');
        button.append(head, excerpt);
        button.onclick = () => read(passage.id, query);
        results.append(button);
      }
      after = response.next_after;
      more.hidden = after === null;
      status.textContent = results.childElementCount
        ? results.childElementCount + (results.childElementCount === 1 ? ' passage shown' : ' passages shown')
        : 'No matching passages.';
    } catch (error) {
      if (generationId !== generation || !dialog.open) return;
      status.textContent = error.message;
      more.hidden = after === null;
    }
  }
  more.onclick = () => load(false);
  form.onsubmit = event => { event.preventDefault(); load(true); };
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  dialog.addEventListener('close', () => dialog.remove(), { once: true });
  document.body.append(dialog);
  dialog.showModal();
  input.focus();
  load(true);
}

async function inspectSourceArtifacts(sourceId, sourceName, metaText = '') {
  const dialog = document.createElement('dialog');
  dialog.className = 'artifacts-dialog';
  dialog.setAttribute('aria-labelledby', 'art-title');
  dialog.innerHTML = `
    <div class="dialogbar">
      <div>
        <h2 id="art-title"></h2>
        <small data-art-meta></small>
      </div>
      <button type="button" data-close>${readerIcon('close')} <span>Close</span></button>
    </div>
    <div class="art-tabs" role="tablist">
      <button type="button" role="tab" class="art-tab active" data-art-tab="md" aria-selected="true">${readerIcon('file')} <span>Obsidian .md</span></button>
      <button type="button" role="tab" class="art-tab" data-art-tab="json" aria-selected="false">${readerIcon('unit')} <span>Structured .json</span></button>
      <button type="button" class="art-copy-btn" data-art-copy>${readerIcon('copy')} <span>Copy</span></button>
    </div>
    <div class="art-path" data-art-path></div>
    <p role="status" data-art-status>Loading dual-storage artifacts…</p>
    <div class="art-pane" data-pane="md">
      <div class="art-md-controls">
        <button type="button" class="art-toggle-raw" data-toggle-raw>Show raw Markdown</button>
      </div>
      <div class="art-md-rendered" data-md-rendered></div>
      <pre class="art-pre" data-md-raw hidden></pre>
    </div>
    <div class="art-pane" data-pane="json" hidden>
      <div class="art-json-stats" data-json-stats></div>
      <pre class="art-pre" data-json-raw></pre>
    </div>`;

  const titleEl = dialog.querySelector('#art-title');
  titleEl.textContent = (sourceName || 'Source') + ' — Dual Artifacts';
  const metaEl = dialog.querySelector('[data-art-meta]');
  metaEl.textContent = metaText || '';
  metaEl.hidden = !metaText;

  const statusEl = dialog.querySelector('[data-art-status]');
  const pathEl = dialog.querySelector('[data-art-path]');
  const mdPane = dialog.querySelector('[data-pane="md"]');
  const jsonPane = dialog.querySelector('[data-pane="json"]');
  const mdRendered = dialog.querySelector('[data-md-rendered]');
  const mdRaw = dialog.querySelector('[data-md-raw]');
  const toggleRawBtn = dialog.querySelector('[data-toggle-raw]');
  const jsonStats = dialog.querySelector('[data-json-stats]');
  const jsonRaw = dialog.querySelector('[data-json-raw]');
  const copyBtn = dialog.querySelector('[data-art-copy]');

  let activeTab = 'md';
  let showRawMd = false;
  let loadedData = { md: '', jsonText: '' };

  function syncTabs() {
    dialog.querySelectorAll('[data-art-tab]').forEach(btn => {
      const isAct = btn.dataset.artTab === activeTab;
      btn.classList.toggle('active', isAct);
      btn.setAttribute('aria-selected', isAct ? 'true' : 'false');
    });
    mdPane.hidden = activeTab !== 'md';
    jsonPane.hidden = activeTab !== 'json';
    if (loadedData.mdPath || loadedData.jsonPath) {
      pathEl.textContent = activeTab === 'md'
        ? (loadedData.mdPath ? 'File: ' + loadedData.mdPath : 'Markdown artifact generated in memory')
        : (loadedData.jsonPath ? 'File: ' + loadedData.jsonPath : 'JSON artifact generated in memory');
    }
  }

  dialog.querySelectorAll('[data-art-tab]').forEach(btn => {
    btn.onclick = () => {
      activeTab = btn.dataset.artTab;
      syncTabs();
    };
  });

  toggleRawBtn.onclick = () => {
    showRawMd = !showRawMd;
    mdRendered.hidden = showRawMd;
    mdRaw.hidden = !showRawMd;
    toggleRawBtn.textContent = showRawMd ? 'Show formatted preview' : 'Show raw Markdown';
  };

  copyBtn.onclick = () => {
    const content = activeTab === 'md' ? loadedData.md : loadedData.jsonText;
    if (!content) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(content).then(() => {
        copyBtn.classList.add('is-copied');
        copyBtn.innerHTML = readerIcon('check') + ' <span>Copied</span>';
        setTimeout(() => {
          copyBtn.classList.remove('is-copied');
          copyBtn.innerHTML = readerIcon('copy') + ' <span>Copy</span>';
        }, 1500);
      }).catch(() => {});
    }
  };

  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  dialog.addEventListener('close', () => dialog.remove(), { once: true });
  document.body.append(dialog);
  dialog.showModal();

  try {
    const res = await api(path('source/' + sourceId + '/artifacts'));
    if (!dialog.open) return;

    const metaParts = [
      res.doc_type ? 'Type: ' + res.doc_type : '',
      res.course_name ? 'Course: ' + res.course_name : '',
      res.unit_number != null ? 'Unit ' + res.unit_number + (res.unit_title ? ' · ' + res.unit_title : '') : '',
      res.stage ? 'Stage: ' + res.stage : '',
    ].filter(Boolean);
    if (metaParts.length) {
      metaEl.textContent = metaParts.join(' · ');
      metaEl.hidden = false;
    }

    const mdContent = String(res.md_content || '');
    const jsonData = res.json_data || {};
    const jsonText = typeof jsonData === 'string' ? jsonData : JSON.stringify(jsonData, null, 2);

    loadedData = {
      md: mdContent,
      jsonText: jsonText,
      mdPath: res.md_path || '',
      jsonPath: res.json_path || '',
    };

    mdRaw.textContent = mdContent || '(No .md artifact available yet)';
    if (mdContent) {
      let bodyForRender = mdContent;
      let frontmatterHtml = '';
      const fmMatch = mdContent.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$/);
      if (fmMatch) {
        frontmatterHtml = '<details class="art-frontmatter"><summary>YAML Frontmatter</summary><pre>' +
          esc(fmMatch[1]) + '</pre></details>';
        bodyForRender = fmMatch[2];
      }
      const renderedBody = typeof window.renderRichAnswer === 'function'
        ? window.renderRichAnswer(bodyForRender)
        : '<pre>' + esc(bodyForRender) + '</pre>';
      mdRendered.innerHTML = frontmatterHtml + renderedBody;
      if (window.FolioMarkdownMath && typeof window.FolioMarkdownMath.wireRichAnswerHandlers === 'function') {
        window.FolioMarkdownMath.wireRichAnswerHandlers(mdRendered);
      }
    } else {
      mdRendered.innerHTML = '<p class="desc">No Markdown artifact saved for this source yet.</p>';
    }

    const jObj = typeof jsonData === 'object' && jsonData ? jsonData : {};
    const statItems = [];
    if (Array.isArray(jObj.chunks)) statItems.push(jObj.chunks.length + ' chunks');
    if (Array.isArray(jObj.questions)) statItems.push(jObj.questions.length + ' questions');
    if (Array.isArray(jObj.entities)) statItems.push(jObj.entities.length + ' entities');
    if (Array.isArray(jObj.relationships)) statItems.push(jObj.relationships.length + ' relationships');
    if (Array.isArray(jObj.syllabus_units)) statItems.push(jObj.syllabus_units.length + ' syllabus units');
    jsonStats.innerHTML = statItems.map(t => '<span class="coverage-pill">' + esc(t) + '</span>').join('');
    jsonRaw.textContent = jsonText || '{}';

    statusEl.textContent = '';
    statusEl.hidden = true;
    syncTabs();
  } catch (error) {
    if (!dialog.open) return;
    statusEl.textContent = error.message || 'Could not load artifacts.';
  }
}

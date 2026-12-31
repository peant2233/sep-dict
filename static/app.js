(() => {
  'use strict';

  // FastDOM
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const main = $('#main');
  const searchDialog = $('#search-dialog');
  const overlayInput = $('#overlay-search-input');
  const overlayResults = $('#overlay-results');
  const overlayForm = $('#overlay-search-form');

  const state = {
    meta: null,
    metaPromise: null,
    routeSeq: 0,
    bookmarks: new Set(),
    overlay: { seq: 0, timer: 0, controller: null, items: [], active: -1, query: '' },
    tocObserver: null,
    loadingMeta: false,
    ai: null,
    aiFromStorage: false,
    aiAttempted: new Set(),
    currentEntry: null,
  };

  const KIND_LABEL = { entry: '中文译文', untranslated: '待译', collection: '专题' };
  const KIND_CLASS = { entry: 'translated', untranslated: 'untranslated', collection: 'collection' };
  const SUPPORTED_TERMS = ['道德运气', '知识论证', '康德', '正义', '意识', '个人同一性'];
  const TOC_EXCLUDE = /^(bibliography|references|academic tools|other internet resources|related entries|参考书目|参考文献|学术工具|相关条目|其他互联网资源)$/i;
  const AI_STORAGE_KEY = 'sep-ai-config';
  const AI_PRESETS = {
    deepseek: { baseUrl: 'https://api.deepseek.com', model: 'deepseek-chat' },
    openai: { baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
    ollama: { baseUrl: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b' },
  };

  // ------------------------------------------------------------------
  // Small helpers
  // ------------------------------------------------------------------
  function esc(value) {
    return String(value == null ? '' : value)
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;')
      .replaceAll("'", '&#039;');
  }

  function escAttr(value) {
    return esc(value);
  }

  function icon(name, cls = '') {
    return `<svg class="icon ${cls}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
  }

  function debounce(fn, wait) {
    let t = 0;
    return (...args) => {
      clearTimeout(t);
      t = setTimeout(() => fn(...args), wait);
    };
  }

  function escapeRegExp(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  function highlightText(text, query) {
    const safe = esc(text || '');
    const terms = Array.from(new Set(String(query || '').split(/\s+/).map((t) => t.trim()).filter(Boolean)))
      .sort((a, b) => b.length - a.length);
    if (!terms.length) return safe;
    let out = safe;
    for (const term of terms) {
      const escaped = esc(term);
      if (!escaped) continue;
      out = out.replace(new RegExp(escapeRegExp(escaped), 'gi'), (m) => `<mark>${m}</mark>`);
    }
    return out;
  }

  function fmt(n) {
    return Number(n || 0).toLocaleString('zh-CN');
  }

  function label(kind) {
    return KIND_LABEL[kind] || '词条';
  }

  function badge(kind) {
    return `<span class="badge badge-${KIND_CLASS[kind] || 'default'}">${label(kind)}</span>`;
  }

  function setTitle(text) {
    document.title = text ? `${text} · SEP 哲学词典` : 'SEP 哲学词典';
  }

  function setMain(html) {
    main.innerHTML = html;
    main.classList.remove('page-exit');
    const page = main.firstElementChild;
    if (page) {
      page.classList.add('page-enter');
    }
  }

  function setPageTitle(title) {
    document.title = title ? `${title} · SEP 哲学词典` : 'SEP 哲学词典';
  }

  function showToast(message) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = message;
    el.classList.add('show');
    clearTimeout(showToast.timer);
    showToast.timer = setTimeout(() => el.classList.remove('show'), 2200);
  }

  async function api(path) {
    const res = await fetch(path, { headers: { Accept: 'application/json' } });
    if (!res.ok) {
      let message = `请求失败（${res.status}）`;
      try {
        const data = await res.json();
        if (data && data.error) message = data.error;
      } catch (e) { /* ignore */ }
      throw new Error(message);
    }
    return res.json();
  }

  async function apiPost(path, body) {
    const res = await fetch(path, {
      method: 'POST',
      headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      let message = `请求失败（${res.status}）`;
      try {
        const data = await res.json();
        if (data && data.error) message = data.error;
      } catch (e) { /* ignore */ }
      throw new Error(message);
    }
    return res.json();
  }

  function loadingHtml(text = '正在翻开词典…') {
    return `
      <div class="page page-loading">
        <div class="loading-spinner" aria-hidden="true"></div>
        <p>${esc(text)}</p>
      </div>`;
  }

  function errorHtml(message) {
    return `
      <div class="page narrow-page">
        <div class="empty-state">
          <p class="eyebrow">SOMETHING WENT WRONG</p>
          <h1>这一页暂时打不开</h1>
          <p>${esc(message || '发生了一个意外错误。')}</p>
          <div class="empty-actions">
            <button class="button primary" type="button" data-reload>重新加载</button>
            <a class="button ghost" href="/">回到首页</a>
          </div>
        </div>
      </div>`;
  }

  async function getMeta() {
    if (state.meta) return state.meta;
    if (!state.metaPromise) {
      state.metaPromise = api('/api/meta').then((m) => {
        state.meta = m;
        if (state.ai) {
          state.ai.hasServerKey = !!m.ai?.server_key;
          if (!state.aiFromStorage) {
            if (m.ai?.base_url) state.ai.baseUrl = m.ai.base_url;
            if (m.ai?.model) state.ai.model = m.ai.model;
          }
        }
        return m;
      });
    }
    return state.metaPromise;
  }

  // ------------------------------------------------------------------
  // AI reference settings + generation
  // ------------------------------------------------------------------
  function aiDefaults() {
    const metaAi = state.meta?.ai || {};
    return {
      preset: 'deepseek',
      baseUrl: metaAi.base_url || AI_PRESETS.deepseek.baseUrl,
      model: metaAi.model || AI_PRESETS.deepseek.model,
      apiKey: '',
      auto: true,
      hasServerKey: !!metaAi.server_key,
    };
  }

  function loadAiConfig() {
    let stored = {};
    try {
      stored = JSON.parse(localStorage.getItem(AI_STORAGE_KEY) || '{}') || {};
    } catch (e) {
      stored = {};
    }
    const defaults = aiDefaults();
    state.aiFromStorage = Boolean(stored.baseUrl || stored.model || stored.preset || stored.apiKey);
    state.ai = {
      preset: stored.preset && (AI_PRESETS[stored.preset] || stored.preset === 'custom') ? stored.preset : defaults.preset,
      baseUrl: stored.baseUrl || defaults.baseUrl,
      model: stored.model || defaults.model,
      apiKey: stored.apiKey || '',
      auto: stored.auto !== undefined ? !!stored.auto : defaults.auto,
      hasServerKey: defaults.hasServerKey,
    };
  }

  function saveAiConfig() {
    if (!state.ai) return;
    try {
      localStorage.setItem(AI_STORAGE_KEY, JSON.stringify({
        preset: state.ai.preset,
        baseUrl: state.ai.baseUrl,
        model: state.ai.model,
        apiKey: state.ai.apiKey,
        auto: state.ai.auto,
      }));
    } catch (e) { /* ignore */ }
  }

  function isLocalApiBase(baseUrl) {
    try {
      const host = new URL(baseUrl).hostname.toLowerCase();
      return host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]';
    } catch (e) {
      return false;
    }
  }

  function aiConfigured() {
    if (!state.ai || !state.ai.baseUrl) return false;
    return Boolean(state.ai.apiKey || state.ai.hasServerKey || isLocalApiBase(state.ai.baseUrl));
  }

  async function openAiSettings() {
    if (!state.ai) loadAiConfig();
    if (!state.meta) {
      try { await getMeta(); } catch (e) { /* use defaults */ }
    }
    const dialog = $('#ai-settings-dialog');
    if (!dialog) return;
    if (state.meta?.ai) state.ai.hasServerKey = !!state.meta.ai.server_key;
    const preset = $('#ai-preset');
    if (preset) {
      preset.value = AI_PRESETS[state.ai.preset] || state.ai.preset === 'custom' ? state.ai.preset : 'custom';
    }
    const base = $('#ai-base');
    const model = $('#ai-model');
    const key = $('#ai-key');
    const auto = $('#ai-auto');
    if (base) base.value = state.ai.baseUrl || '';
    if (model) model.value = state.ai.model || '';
    if (key) key.value = state.ai.apiKey || '';
    if (auto) auto.checked = !!state.ai.auto;
    const status = $('#ai-server-status');
    if (status) {
      status.hidden = !state.ai.hasServerKey;
      status.textContent = state.ai.hasServerKey ? '服务器端已经配置 API Key，这里可以留空。' : '';
    }
    if (!dialog.open) {
      try { dialog.showModal(); } catch (e) { dialog.setAttribute('open', ''); }
    }
    setTimeout(() => preset?.focus(), 60);
  }

  function closeAiSettings() {
    const dialog = $('#ai-settings-dialog');
    if (dialog && dialog.open) {
      try { dialog.close(); } catch (e) { dialog.removeAttribute('open'); }
    }
  }

  function applyAiPreset() {
    const preset = $('#ai-preset')?.value || '';
    const spec = AI_PRESETS[preset];
    if (!spec) return;
    const base = $('#ai-base');
    const model = $('#ai-model');
    if (base) base.value = spec.baseUrl;
    if (model) model.value = spec.model;
  }

  function saveAiSettings(event) {
    event?.preventDefault();
    const base = ($('#ai-base')?.value || '').trim();
    const model = ($('#ai-model')?.value || '').trim();
    const apiKey = ($('#ai-key')?.value || '').trim();
    const auto = !!$('#ai-auto')?.checked;
    const preset = $('#ai-preset')?.value || 'custom';
    let parsed;
    try {
      parsed = new URL(base);
    } catch (e) {
      showToast('API Base URL 格式不正确');
      return;
    }
    if (!['http:', 'https:'].includes(parsed.protocol)) {
      showToast('API Base URL 需要以 http:// 或 https:// 开头');
      return;
    }
    state.ai = {
      ...(state.ai || {}),
      preset,
      baseUrl: base,
      model: model || AI_PRESETS[preset]?.model || state.ai?.model || '',
      apiKey,
      auto,
      hasServerKey: !!state.ai?.hasServerKey,
    };
    state.aiFromStorage = true;
    saveAiConfig();
    state.aiAttempted.delete(state.currentEntry?.slug);
    closeAiSettings();
    showToast('AI 设置已保存');
    if (state.currentEntry && state.currentEntry.kind === 'untranslated' && !state.currentEntry.ai_reference) {
      generateAiReference(state.currentEntry, { auto: false });
    }
  }

  function aiReferenceHeader(data) {
    return `
      <div class="ai-reference-head">
        <span class="ai-reference-label">${icon('spark')} AI 参考</span>
        <span class="badge badge-ai">仅供参考</span>
        ${data?.model ? `<span class="ai-reference-model">${esc(data.model)}</span>` : ''}
      </div>`;
  }

  function aiReferenceHtml(entry) {
    const data = entry.ai_reference;
    if (!data) return '';
    return `
      ${aiReferenceHeader(data)}
      <p class="ai-reference-text">${esc(data.text).replace(/\n/g, '<br>')}</p>
      <p class="ai-reference-note">根据 SEP 英文条目开头自动生成，可能不准确；请对照英文原文。</p>
      <div class="ai-reference-actions">
        ${entry.source_url ? `<a class="text-link" href="${escAttr(entry.source_url)}" target="_blank" rel="noopener">查看 SEP 英文原文 ${icon('external')}</a>` : ''}
        <button class="text-link" type="button" data-ai-regenerate>重新生成</button>
        <button class="text-link" type="button" data-open-ai-settings>API 设置</button>
      </div>`;
  }

  function aiEmptyHtml(entry) {
    return `
      ${aiReferenceHeader(null)}
      <p class="ai-reference-text">这个词条暂无中文正文。配置一个 OpenAI 兼容的 API 后，词典可以根据 SEP 英文条目开头，为它生成一段简短的中文参考。</p>
      <p class="ai-reference-note">API Key 只保存在当前浏览器；生成内容会缓存在本地数据库。</p>
      <div class="ai-reference-actions">
        <button class="button primary small" type="button" data-open-ai-settings>配置 API</button>
        <button class="button ghost small" type="button" data-ai-generate>生成参考</button>
      </div>`;
  }

  function aiReadyHtml(entry) {
    return `
      ${aiReferenceHeader({ model: state.ai?.model || '' })}
      <p class="ai-reference-text">已配置 AI API。点击下方按钮，根据 SEP 英文条目开头生成一段中文参考。</p>
      <p class="ai-reference-note">生成内容仅供参考，不会替代 SEP 原文。</p>
      <div class="ai-reference-actions">
        <button class="button primary small" type="button" data-ai-generate>生成中文参考</button>
        <button class="text-link" type="button" data-open-ai-settings>API 设置</button>
      </div>`;
  }

  function aiLoadingHtml() {
    return `
      ${aiReferenceHeader(null)}
      <div class="ai-loading-row"><span class="loading-spinner small" aria-hidden="true"></span><span>正在根据 SEP 英文条目开头生成中文参考…</span></div>
      <p class="ai-reference-note">首次生成可能需要十几秒。</p>`;
  }

  function aiErrorHtml(message) {
    return `
      ${aiReferenceHeader(null)}
      <p class="ai-reference-text ai-error-text">生成失败：${esc(message)}</p>
      <p class="ai-reference-note">请检查 API Key、Base URL、模型名称，或稍后重试。</p>
      <div class="ai-reference-actions">
        <button class="button primary small" type="button" data-ai-generate>重试</button>
        <button class="button ghost small" type="button" data-open-ai-settings>检查 API 设置</button>
      </div>`;
  }

  async function generateAiReference(entry, opts = {}) {
    if (!entry || entry.kind !== 'untranslated') return;
    if (!aiConfigured()) {
      await openAiSettings();
      return;
    }
    const force = !!opts.force;
    const box = $('#ai-reference-body');
    if (!box) return;
    state.aiAttempted.add(entry.slug);
    box.innerHTML = aiLoadingHtml();
    try {
      const data = await apiPost('/api/ai/reference', {
        slug: entry.slug,
        base_url: state.ai.baseUrl,
        api_key: state.ai.apiKey || '',
        model: state.ai.model || '',
        force,
      });
      entry.ai_reference = {
        text: data.text,
        model: data.model || state.ai.model || '',
        created_at: data.created_at || '',
      };
      if (state.currentEntry && state.currentEntry.slug === entry.slug) {
        state.currentEntry.ai_reference = entry.ai_reference;
        const live = $('#ai-reference-body');
        if (live) live.innerHTML = aiReferenceHtml(entry);
        refreshAiSettings?.(entry);
      }
    } catch (err) {
      if (state.currentEntry && state.currentEntry.slug === entry.slug) {
        const live = $('#ai-reference-body');
        if (live) live.innerHTML = aiErrorHtml(err.message || '未知错误');
      }
    }
  }

  function refreshAiSettings(entry) {
    // Reserved for future per-entry controls; keeps the render path easy to extend.
  }

  async function setupAi(entry) {
    state.currentEntry = entry;
    if (!entry || entry.kind !== 'untranslated') return;
    const card = $('#ai-reference-card');
    const box = $('#ai-reference-body');
    if (!card || !box) return;
    if (entry.ai_reference) {
      box.innerHTML = aiReferenceHtml(entry);
      return;
    }
    // A direct entry URL may render before /api/meta has answered; wait for it
    // so a server-side API key is known before deciding whether to auto-generate.
    if (!state.meta) {
      try { await getMeta(); } catch (e) { /* use local config */ }
    }
    if (!aiConfigured()) {
      box.innerHTML = aiEmptyHtml(entry);
      return;
    }
    if (state.ai.auto && !state.aiAttempted.has(entry.slug)) {
      generateAiReference(entry, { auto: true });
      return;
    }
    box.innerHTML = aiReadyHtml(entry);
  }

  // ------------------------------------------------------------------
  // Theme + bookmarks
  // ------------------------------------------------------------------
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('sep-theme', theme); } catch (e) { /* ignore */ }
    const btn = $('#theme-toggle');
    if (btn) btn.setAttribute('aria-label', theme === 'dark' ? '切换到浅色主题' : '切换到深色主题');
  }

  function toggleTheme() {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    applyTheme(next);
  }

  function loadBookmarks() {
    try {
      const raw = JSON.parse(localStorage.getItem('sep-bookmarks') || '[]');
      state.bookmarks = new Set(Array.isArray(raw) ? raw.filter((x) => typeof x === 'string') : []);
    } catch (e) {
      state.bookmarks = new Set();
    }
  }

  function saveBookmarks() {
    try { localStorage.setItem('sep-bookmarks', JSON.stringify([...state.bookmarks])); } catch (e) { /* ignore */ }
  }

  function toggleBookmark(slug) {
    if (!slug) return;
    if (state.bookmarks.has(slug)) {
      state.bookmarks.delete(slug);
      showToast('已取消收藏');
    } else {
      state.bookmarks.add(slug);
      showToast('已收藏到本地浏览器');
    }
    saveBookmarks();
    refreshBookmarkButtons();
    if (location.pathname === '/bookmarks') {
      setTimeout(renderBookmarks, 60);
    }
  }

  function refreshBookmarkButtons() {
    $$('[data-bookmark]').forEach((btn) => {
      const slug = btn.dataset.bookmark;
      if (!slug) return;
      const active = state.bookmarks.has(slug);
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      const use = btn.querySelector('use');
      if (use) use.setAttribute('href', active ? '#i-bookmark-filled' : '#i-bookmark');
      const text = btn.querySelector('span');
      if (text) text.textContent = active ? '已收藏' : '收藏';
    });
  }

  // ------------------------------------------------------------------
  // Routing
  // ------------------------------------------------------------------
  function navigate(url, push = true) {
    if (!url) return;
    if (push) history.pushState({}, '', url);
    closeSearchDialog();
    handleRoute();
  }

  function handleRoute() {
    const path = (location.pathname.replace(/\/+$/, '') || '/');
    const params = new URLSearchParams(location.search);
    const seq = ++state.routeSeq;
    state.routeSeq = seq;
    state.currentEntry = null;
    updateActiveNav(path);
    closeSearchDialog();
    closeAiSettings();
    main.scrollTop = 0;
    window.scrollTo({ top: 0, behavior: 'auto' });

    if (path === '/' || path === '') {
      renderHome(seq);
    } else if (path === '/search') {
      renderSearchPage(params, seq);
    } else if (path === '/browse') {
      renderBrowsePage(params, seq);
    } else if (path === '/about') {
      renderAbout(seq);
    } else if (path === '/bookmarks') {
      renderBookmarks(seq);
    } else if (path.startsWith('/entry/')) {
      let slug = path.slice('/entry/'.length);
      try { slug = decodeURIComponent(slug); } catch (e) { /* keep */ }
      renderEntry(slug, seq);
    } else {
      renderNotFound(seq);
    }
    updateReadingChrome();
  }

  function updateActiveNav(path) {
    let active = '';
    if (path === '/') active = 'home';
    else if (path === '/browse') active = 'browse';
    else if (path === '/bookmarks') active = 'bookmarks';
    else if (path === '/about') active = 'about';
    $$('.site-nav a').forEach((a) => {
      a.classList.toggle('is-active', a.dataset.nav === active);
    });
  }

  function renderNotFound() {
    setMain(`
      <div class="page narrow-page">
        <div class="empty-state">
          <p class="eyebrow">404 · NOT FOUND</p>
          <h1>没有找到这一页</h1>
          <p>也许它被译成了另一个名字。试试在词典里搜索，或者从字母表开始翻阅。</p>
          <div class="empty-actions">
            <a class="button primary" href="/">回到首页</a>
            <button class="button ghost" type="button" data-open-search>搜索词条</button>
          </div>
        </div>
      </div>`);
  }

  // ------------------------------------------------------------------
  // Search overlay
  // ------------------------------------------------------------------
  function openSearchDialog(initial = '') {
    if (!searchDialog) return;
    if (searchDialog.open) {
      if (initial.trim() && overlayInput.value !== initial) {
        overlayInput.value = initial;
        runOverlaySearch(initial.trim());
      }
      overlayInput.focus();
      return;
    }
    try { searchDialog.showModal(); } catch (e) { searchDialog.setAttribute('open', ''); }
    overlayInput.value = initial;
    setTimeout(() => {
      overlayInput.focus();
      overlayInput.select();
    }, 30);
    if (initial.trim()) {
      runOverlaySearch(initial.trim());
    } else {
      renderOverlayEmpty();
    }
  }

  function closeSearchDialog() {
    if (searchDialog && searchDialog.open) {
      try { searchDialog.close(); } catch (e) { searchDialog.removeAttribute('open'); }
    }
  }

  function renderOverlayEmpty(query = '') {
    overlayResults.innerHTML = `
      <div class="overlay-empty">
        <p class="eyebrow">${query ? 'NO MATCHES' : 'SEARCH'}</p>
        <p>${query ? '没有找到匹配的词条，试试更短的关键词。' : '输入关键词，开始检索。'}</p>
        <div class="overlay-hints">
          ${SUPPORTED_TERMS.slice(0, 4).map((t) => `<button type="button" class="hint-chip" data-overlay-term="${escAttr(t)}">${esc(t)}</button>`).join('')}
        </div>
      </div>`;
  }

  function renderOverlayLoading(query) {
    overlayResults.innerHTML = `
      <div class="overlay-empty">
        <p class="eyebrow">SEARCHING</p>
        <p>正在检索“${esc(query)}”…</p>
      </div>`;
  }

  function overlayRow(item, index) {
    const title = item.title_zh || item.title_en || item.slug;
    const second = item.title_zh ? item.title_en : '';
    return `
      <a class="overlay-row" href="/entry/${encodeURIComponent(item.slug)}" data-overlay-index="${index}" role="option">
        <span class="overlay-row-main">
          <span class="overlay-row-title">${esc(title)}</span>
          ${second ? `<span class="overlay-row-sub">${esc(second)}</span>` : ''}
        </span>
        <span class="overlay-row-meta">${badge(item.kind)}</span>
      </a>`;
  }

  function renderOverlayResults(data) {
    const items = data.items || [];
    state.overlay.items = items;
    state.overlay.active = -1;
    if (!items.length) {
      renderOverlayEmpty(state.overlay.query);
      return;
    }
    overlayResults.innerHTML = `
      <div class="overlay-result-meta">找到约 ${fmt(data.total || items.length)} 条${data.partial ? '（展示前 ' + items.length + ' 条）' : ''}</div>
      <div class="overlay-list" role="listbox" aria-label="搜索建议">
        ${items.map(overlayRow).join('')}
      </div>
      <a class="overlay-all" href="/search?q=${encodeURIComponent(data.query || state.overlay.query)}">
        查看全部结果 ${icon('right')}
      </a>`;
  }

  function setOverlayActive(index) {
    const rows = $$('.overlay-row', overlayResults);
    if (!rows.length) return;
    const next = Math.max(0, Math.min(rows.length - 1, index));
    state.overlay.active = next;
    rows.forEach((row, i) => row.classList.toggle('is-active', i === next));
    rows[next].scrollIntoView({ block: 'nearest' });
  }

  function runOverlaySearch(query) {
    state.overlay.query = query;
    const seq = ++state.overlay.seq;
    if (state.overlay.controller) state.overlay.controller.abort();
    const controller = new AbortController();
    state.overlay.controller = controller;
    if (!query) {
      renderOverlayEmpty();
      return;
    }
    renderOverlayLoading(query);
    api(`/api/suggest?q=${encodeURIComponent(query)}`)
      .then((data) => {
        if (seq !== state.overlay.seq) return;
        renderOverlayResults(data);
      })
      .catch((err) => {
        if (seq !== state.overlay.seq) return;
        overlayResults.innerHTML = `<div class="overlay-empty"><p class="eyebrow">SEARCH FAILED</p><p>${esc(err.message)}</p></div>`;
      });
  }

  const debouncedOverlaySearch = debounce((q) => runOverlaySearch(q), 160);

  function bindOverlay() {
    if (!searchDialog) return;
    overlayInput.addEventListener('input', () => {
      const q = overlayInput.value.trim();
      state.overlay.query = q;
      if (!q) {
        state.overlay.seq++;
        renderOverlayEmpty();
        return;
      }
      debouncedOverlaySearch(q);
    });

    overlayInput.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setOverlayActive(state.overlay.active + 1);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setOverlayActive(state.overlay.active - 1);
      } else if (e.key === 'Enter' && state.overlay.active >= 0) {
        e.preventDefault();
        const item = state.overlay.items[state.overlay.active];
        if (item) {
          navigate(`/entry/${encodeURIComponent(item.slug)}`);
        }
      }
    });

    overlayForm.addEventListener('submit', (e) => {
      e.preventDefault();
      const q = overlayInput.value.trim();
      if (!q) return;
      navigate(`/search?q=${encodeURIComponent(q)}`);
    });

    overlayResults.addEventListener('click', (e) => {
      const hint = e.target.closest('[data-overlay-term]');
      if (hint) {
        overlayInput.value = hint.dataset.overlayTerm;
        overlayInput.focus();
        runOverlaySearch(overlayInput.value);
      }
    });

    searchDialog.addEventListener('click', (e) => {
      if (e.target === searchDialog) closeSearchDialog();
    });
    searchDialog.addEventListener('close', () => {
      state.overlay.seq++;
      if (overlayInput) overlayInput.value = '';
    });
    $('#overlay-search-close')?.addEventListener('click', closeSearchDialog);
  }

  // ------------------------------------------------------------------
  // Search page
  // ------------------------------------------------------------------
  function searchFormMarkup(query = '', translated = false, large = true) {
    return `
      <form class="search-form ${large ? 'search-form-large' : ''}" data-search-form role="search" autocomplete="off">
        <svg class="icon search-form-icon" aria-hidden="true"><use href="#i-search"></use></svg>
        <input type="search" name="q" value="${escAttr(query)}" placeholder="搜索词条、作者或正文…" aria-label="搜索中文词条、英文原名或正文" spellcheck="false" autofocus>
        <label class="check-inline">
          <input type="checkbox" name="translated" ${translated ? 'checked' : ''}>
          <span>仅看中文译文</span>
        </label>
        <button class="button primary" type="submit">检索</button>
      </form>`;
  }

  async function renderSearchPage(params, seq) {
    const query = (params.get('q') || '').trim();
    const translated = params.get('translated') === '1';
    setPageTitle(query ? `搜索：${query}` : '搜索');
    setMain(`
      <div class="page search-page">
        <header class="page-heading">
          <p class="eyebrow">SEARCH</p>
          <h1>检索词条</h1>
          <p class="lede">中文标题、英文原名、作者与正文都可以被检索。</p>
        </header>
        <div class="search-panel">
          ${searchFormMarkup(query, translated)}
          <div class="search-scope-note">全文检索使用本地 FTS 索引 · 中文按字切分，支持中文子串与英文单词前缀</div>
        </div>
        <div id="search-results" class="search-results" aria-live="polite"></div>
      </div>`);

    const searchForm = $('[data-search-form]', main);
    const searchTranslated = searchForm?.querySelector('input[name="translated"]');
    searchTranslated?.addEventListener('change', () => {
      const q = (searchForm.querySelector('input[name="q"]')?.value || '').trim();
      if (q) navigate(`/search?q=${encodeURIComponent(q)}${searchTranslated.checked ? '&translated=1' : ''}`);
    });

    const results = $('#search-results');
    if (!query) {
      results.innerHTML = `
        <div class="empty-state compact">
          <p class="eyebrow">START HERE</p>
          <h2>从一个问题开始</h2>
          <p>可以试试这些词条，或者直接输入一个你好奇的概念。</p>
          <div class="overlay-hints">
            ${SUPPORTED_TERMS.map((t) => `<button type="button" class="hint-chip" data-search-term="${escAttr(t)}">${esc(t)}</button>`).join('')}
          </div>
        </div>`;
      return;
    }

    results.innerHTML = loadingHtml(`正在检索“${query}”…`);
    try {
      const data = await api(`/api/search?q=${encodeURIComponent(query)}&limit=30${translated ? '&translated=1' : ''}`);
      if (seq !== state.routeSeq) return;
      if (!data.items.length) {
        results.innerHTML = `
          <div class="empty-state compact">
            <p class="eyebrow">NO RESULTS</p>
            <h2>没有找到“${esc(query)}”</h2>
            <p>试试更短的关键词、英文原名，或取消“仅看中文译文”。</p>
            <div class="overlay-hints">
              ${SUPPORTED_TERMS.slice(0, 4).map((t) => `<button type="button" class="hint-chip" data-search-term="${escAttr(t)}">${esc(t)}</button>`).join('')}
            </div>
          </div>`;
        return;
      }
      const count = data.partial ? `${fmt(data.total)}+` : fmt(data.total);
      results.innerHTML = `
        <div class="result-header">
          <div>
            <p class="eyebrow">RESULTS</p>
            <h2>“${highlightText(query, query)}”</h2>
          </div>
          <p class="result-count">找到 ${count} 条${data.partial ? '，当前显示前 ' + data.items.length + ' 条' : ''}</p>
        </div>
        <div class="result-list">
          ${data.items.map((item) => resultCard(item, query)).join('')}
        </div>
        ${data.partial ? `<p class="result-footnote">结果较多，已按相关度和标题匹配优先排序。可以缩小关键词范围继续查找。</p>` : ''}`;
    } catch (err) {
      if (seq !== state.routeSeq) return;
      results.innerHTML = `
        <div class="empty-state compact">
          <p class="eyebrow">SEARCH FAILED</p>
          <h2>检索暂时不可用</h2>
          <p>${esc(err.message)}</p>
          <div class="empty-actions"><button class="button primary" type="button" data-reload>重试</button></div>
        </div>`;
    }
  }

  function resultCard(item, query = '', opts = {}) {
    const title = item.title_zh || item.title_en || item.slug;
    const second = item.title_zh ? item.title_en : '';
    const summary = item.summary || (item.kind === 'untranslated' ? '此条目暂无中文译文，可查看 SEP 英文原版。' : item.kind === 'collection' ? '这是一个专题目录页。' : '');
    const authors = item.authors ? `<span class="result-authors">${esc(item.authors)}</span>` : '';
    const category = item.category ? `<span class="result-category">${esc(item.category)}</span>` : '';
    const reading = item.reading_minutes ? `<span>${item.reading_minutes} 分钟</span>` : '';
    return `
      <article class="result-card ${opts.compact ? 'compact' : ''}">
        <div class="result-topline">
          <div class="result-tags">${category}${badge(item.kind)}</div>
          ${authors}
        </div>
        <h3 class="result-title"><a href="/entry/${encodeURIComponent(item.slug)}">${query ? highlightText(title, query) : esc(title)}</a></h3>
        ${second ? `<p class="result-en">${query ? highlightText(second, query) : esc(second)}</p>` : ''}
        ${summary ? `<p class="result-summary">${query ? highlightText(summary, query) : esc(summary)}</p>` : ''}
        <div class="result-footer">
          <a class="result-more" href="/entry/${encodeURIComponent(item.slug)}">打开词条 ${icon('right')}</a>
          ${reading}
        </div>
      </article>`;
  }

  // ------------------------------------------------------------------
  // Home
  // ------------------------------------------------------------------
  async function renderHome(seq) {
    setPageTitle('');
    setMain(loadingHtml());
    let meta;
    try {
      meta = await getMeta();
    } catch (err) {
      if (seq === state.routeSeq) setMain(errorHtml(err.message));
      return;
    }
    if (seq !== state.routeSeq) return;
    const categories = (meta.categories || []).filter((c) => c.category);
    const topCategories = categories.slice(0, 12);
    const letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('');
    const daily = meta.daily;
    const availableLetters = letters.filter((l) => (meta.letters || {})[l]);
    const extraLetters = Object.keys(meta.letters || {}).filter((l) => !'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.includes(l));
    const allLetters = [...availableLetters, ...extraLetters].sort();

    setMain(`
      <div class="page home-page">
        <section class="hero">
          <div class="hero-orbit" aria-hidden="true"></div>
          <div class="hero-copy">
            <p class="eyebrow">A LOCAL PHILOSOPHY DICTIONARY</p>
            <h1>一部可以<br><em>离线翻阅</em>的 SEP。</h1>
            <p class="hero-lede">以斯坦福哲学百科全书的英文词条为骨架，接入 SEP-CN 的中文译文。按标题、作者或正文检索；按主题和字母浏览；读到一段，就停下来想一会儿。</p>
            <form class="hero-search" data-search-form role="search" autocomplete="off">
              <svg class="icon" aria-hidden="true"><use href="#i-search"></use></svg>
              <input type="search" name="q" placeholder="搜索词条、作者或正文…" aria-label="搜索词条" spellcheck="false">
              <button class="button primary" type="submit">检索</button>
            </form>
            <div class="hero-actions">
              <button class="button ghost" type="button" data-random>${icon('spark')} 随机翻阅</button>
              <button class="button ghost" type="button" data-open-search>${icon('search')} 快捷搜索 <kbd>Ctrl K</kbd></button>
            </div>
            <div class="hero-terms">
              <span>试试</span>
              ${SUPPORTED_TERMS.slice(0, 4).map((t) => `<button type="button" class="term-link" data-search-term="${escAttr(t)}">${esc(t)}</button>`).join('')}
            </div>
          </div>
          <div class="hero-side">
            <div class="hero-card">
              <p class="eyebrow">${new Date().getFullYear()} · LOCAL EDITION</p>
              <div class="hero-card-number">${fmt(meta.translated_count)}</div>
              <p class="hero-card-label">篇中文译文，安静地待在本地。</p>
              <div class="hero-card-rule"></div>
              <p class="hero-card-note">数据快照来自 SEP-CN；英文原条目 ${fmt(meta.official_count)} 个，词条总数 ${fmt(meta.entry_count)} 个。</p>
            </div>
          </div>
        </section>

        <section class="stats-strip" aria-label="词典统计">
          <div class="stat"><span class="stat-number">${fmt(meta.entry_count)}</span><span class="stat-label">词典词条</span></div>
          <div class="stat"><span class="stat-number">${fmt(meta.translated_count)}</span><span class="stat-label">中文译文</span></div>
          <div class="stat"><span class="stat-number">${fmt(meta.official_count)}</span><span class="stat-label">SEP 原条目</span></div>
          <div class="stat"><span class="stat-number">${fmt(categories.length)}</span><span class="stat-label">主题分类</span></div>
        </section>

        ${daily ? `
        <section class="section daily-section">
          <div class="section-heading">
            <div>
              <p class="eyebrow">ENTRY OF THE DAY · ${esc(new Date().toLocaleDateString('zh-CN'))}</p>
              <h2>今日词条</h2>
            </div>
            <a class="text-link" href="/entry/${encodeURIComponent(daily.slug)}">打开阅读 ${icon('right')}</a>
          </div>
          <article class="daily-card">
            <div class="daily-mark" aria-hidden="true">${daily.title_zh ? esc(daily.title_zh.slice(0, 1)) : '哲'}</div>
            <div class="daily-body">
              <div class="daily-kicker">${esc(daily.category || '未分类')} · ${esc(daily.authors || 'SEP')}</div>
              <h3><a href="/entry/${encodeURIComponent(daily.slug)}">${esc(daily.title_zh || daily.title_en)}</a></h3>
              <p class="daily-en">${esc(daily.title_en || '')}</p>
              <p class="daily-summary">${esc(daily.summary || '今天从这一页开始。')}</p>
              <div class="daily-footer">
                <span>${daily.reading_minutes ? daily.reading_minutes + ' 分钟读完' : '词条'}</span>
                <a class="text-link" href="/entry/${encodeURIComponent(daily.slug)}">继续阅读 ${icon('right')}</a>
              </div>
            </div>
          </article>
        </section>` : ''}

        <section class="section">
          <div class="section-heading">
            <div>
              <p class="eyebrow">BROWSE BY THEME</p>
              <h2>按主题翻阅</h2>
            </div>
            <a class="text-link" href="/browse">全部 ${fmt(categories.length)} 个主题 ${icon('right')}</a>
          </div>
          <div class="category-grid">
            ${topCategories.map((c, i) => `
              <a class="category-card" href="/browse?category=${encodeURIComponent(c.category)}">
                <span class="category-index">${String(i + 1).padStart(2, '0')}</span>
                <span class="category-name">${esc(c.category)}</span>
                <span class="category-count">${fmt(c.count)} 条</span>
                <span class="category-arrow">${icon('right')}</span>
              </a>`).join('')}
          </div>
        </section>

        <section class="section">
          <div class="section-heading">
            <div>
              <p class="eyebrow">BROWSE A–Z</p>
              <h2>按字母浏览</h2>
            </div>
            <a class="text-link" href="/browse?translated=1">只看中文译文 ${icon('right')}</a>
          </div>
          <div class="letter-grid" aria-label="英文字母索引">
            ${allLetters.map((l) => {
              const n = (meta.letters || {})[l] || 0;
              const ch = l === '#' ? '#' : l;
              return n
                ? `<a class="letter-cell" href="/browse?letter=${encodeURIComponent(l)}"><strong>${esc(ch)}</strong><span>${fmt(n)}</span></a>`
                : `<span class="letter-cell disabled" aria-disabled="true"><strong>${esc(ch)}</strong><span>0</span></span>`;
            }).join('')}
          </div>
          <p class="letter-note">按英文原名的首字母排列。同一条目的中文标题与英文原名会一起显示。</p>
        </section>

        <section class="section">
          <div class="source-strip">
            <div>
              <p class="eyebrow">ABOUT THIS EDITION</p>
              <h2>不是整座森林，是一张可以带走的书桌。</h2>
              <p>本词典把 SEP-CN 的中文译文、SEP 原条目信息与本地检索索引放在一起。它不是官方 SEP，也不替代英文原版；中文译文为机器翻译，读到关键论证时，请回到原典核对。</p>
            </div>
            <a class="button ghost" href="/about">关于数据、许可与使用 ${icon('right')}</a>
          </div>
        </section>
      </div>`);
  }

  // ------------------------------------------------------------------
  // Browse
  // ------------------------------------------------------------------
  function browseUrl({ letter = '', category = '', translated = false, page = 1 } = {}) {
    const p = new URLSearchParams();
    if (letter) p.set('letter', letter);
    if (category) p.set('category', category);
    if (translated) p.set('translated', '1');
    if (page && page > 1) p.set('page', String(page));
    const qs = p.toString();
    return '/browse' + (qs ? '?' + qs : '');
  }

  async function renderBrowsePage(params, seq) {
    setPageTitle('浏览');
    setMain(loadingHtml());
    let meta;
    try { meta = await getMeta(); } catch (err) {
      if (seq === state.routeSeq) setMain(errorHtml(err.message));
      return;
    }
    if (seq !== state.routeSeq) return;
    const letter = (params.get('letter') || '').toUpperCase();
    const category = params.get('category') || '';
    const translated = params.get('translated') === '1';
    const page = Math.max(1, parseInt(params.get('page') || '1', 10) || 1);
    const categories = meta.categories || [];
    const letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('');
    const available = new Set(Object.keys(meta.letters || {}));
    const browseData = await api(`/api/entries?${new URLSearchParams({
      ...(letter ? { letter } : {}),
      ...(category ? { category } : {}),
      ...(translated ? { translated: '1' } : {}),
      page: String(page),
      per_page: '24',
    }).toString()}`).catch((err) => ({ error: err.message }));
    if (seq !== state.routeSeq) return;
    if (browseData.error) {
      setMain(errorHtml(browseData.error));
      return;
    }

    const activeCategoryName = category || '全部主题';
    const pageTitle = letter ? `字母 ${letter}` : category ? category : translated ? '中文译文' : '全部词条';
    setMain(`
      <div class="page browse-page">
        <header class="page-heading">
          <p class="eyebrow">BROWSE</p>
          <h1>词条浏览</h1>
          <p class="lede">${fmt(meta.entry_count)} 个词条，${fmt(meta.translated_count)} 篇中文译文。按字母或主题慢慢翻。</p>
        </header>

        <div class="browse-controls">
          <div class="browse-filter-row">
            <div class="letter-row" aria-label="字母筛选">
              <a class="letter-pill ${!letter ? 'is-active' : ''}" href="${browseUrl({ category, translated })}">全部</a>
              ${letters.concat(['#']).map((l) => {
                const n = (meta.letters || {})[l] || 0;
                if (!available.has(l) && l !== '#') return '';
                return `<a class="letter-pill ${letter === l ? 'is-active' : ''}" href="${browseUrl({ letter: l, category, translated })}">${esc(l)}<small>${fmt(n)}</small></a>`;
              }).join('')}
            </div>
            <div class="browse-selects">
              <label class="select-wrap">
                <span class="sr-only">主题</span>
                <select id="browse-category" aria-label="按主题筛选">
                  <option value="">全部主题</option>
                  ${categories.map((c) => `<option value="${escAttr(c.category)}" ${c.category === category ? 'selected' : ''}>${esc(c.category)}（${c.count}）</option>`).join('')}
                </select>
                ${icon('right')}
              </label>
              <label class="check-inline">
                <input type="checkbox" id="browse-translated" ${translated ? 'checked' : ''}>
                <span>仅看中文译文</span>
              </label>
              ${(letter || category || translated) ? `<a class="button ghost small" href="/browse">清除筛选</a>` : ''}
            </div>
          </div>
          <div class="browse-summary">
            <span class="browse-current">${esc(pageTitle)}${translated ? ' · 仅中文译文' : ''}</span>
            <span class="browse-count">共 <strong>${fmt(browseData.total)}</strong> 条</span>
          </div>
        </div>

        ${browseData.items.length ? `
          <div class="result-grid">
            ${browseData.items.map((item) => resultCard(item, '', { compact: true })).join('')}
          </div>
          ${renderPagination(browseData, { letter, category, translated })}
        ` : `
          <div class="empty-state compact">
            <p class="eyebrow">NOTHING HERE</p>
            <h2>这一组里还没有词条</h2>
            <p>换一个字母或主题，或者清除筛选条件。</p>
            <div class="empty-actions"><a class="button primary" href="/browse">清除筛选</a></div>
          </div>`}
      </div>`);

    // Bind filter controls (the anchors are handled by the global router).
    const toggle = $('#browse-translated');
    if (toggle) {
      toggle.addEventListener('change', () => {
        navigate(browseUrl({ letter, category, translated: toggle.checked }));
      });
    }
    const select = $('#browse-category');
    if (select) {
      select.addEventListener('change', () => {
        navigate(browseUrl({ letter, category: select.value, translated }));
      });
    }
  }

  function renderPagination(data, opts) {
    if (!data.pages || data.pages <= 1) return '';
    const page = data.page;
    const pages = data.pages;
    const links = [];
    if (page > 1) {
      links.push(`<a class="page-button" href="${browseUrl({ ...opts, page: page - 1 })}" aria-label="上一页">${icon('left')} 上一页</a>`);
    }
    const start = Math.max(1, page - 2);
    const end = Math.min(pages, page + 2);
    for (let i = start; i <= end; i++) {
      links.push(`<a class="page-button ${i === page ? 'is-active' : ''}" href="${browseUrl({ ...opts, page: i })}">${i}</a>`);
    }
    if (page < pages) {
      links.push(`<a class="page-button" href="${browseUrl({ ...opts, page: page + 1 })}" aria-label="下一页">下一页 ${icon('right')}</a>`);
    }
    return `<nav class="pagination" aria-label="分页">${links.join('')}</nav>`;
  }

  // ------------------------------------------------------------------
  // Entry page
  // ------------------------------------------------------------------
  async function renderEntry(slug, seq) {
    setPageTitle('词条');
    setMain(loadingHtml('正在打开词条…'));
    let entry;
    try {
      entry = await api(`/api/entry/${encodeURIComponent(slug)}`);
    } catch (err) {
      if (seq !== state.routeSeq) return;
      if (/404|未找到/.test(err.message)) {
        renderEntryNotFound(slug);
      } else {
        setMain(errorHtml(err.message));
      }
      return;
    }
    if (seq !== state.routeSeq) return;

    const titleZh = entry.title_zh || entry.title_en || entry.slug;
    const titleEn = entry.title_zh ? entry.title_en : '';
    const authors = entry.authors ? `<span class="entry-author">${esc(entry.authors)}</span>` : '';
    const metaBits = [];
    if (entry.published) metaBits.push(`首次发表于 ${esc(entry.published)}`);
    if (entry.updated) metaBits.push(`修订于 ${esc(entry.updated)}`);
    if (entry.reading_minutes) metaBits.push(`约 ${entry.reading_minutes} 分钟读完`);
    const hasHtml = Boolean(entry.html);
    const isEntry = entry.kind === 'entry';
    const isCollection = entry.kind === 'collection';
    const isUntranslated = entry.kind === 'untranslated';
    const sourceLabel = entry.source_slug ? '在 SEP 阅读英文原版' : '查看所属 SEP 条目';
    const sourceLink = entry.source_url
      ? `<a class="action-button" href="${escAttr(entry.source_url)}" target="_blank" rel="noopener">${icon('external')}<span>${esc(sourceLabel)}</span></a>`
      : '';
    const bookmarkActive = state.bookmarks.has(entry.slug);
    const readingControl = hasHtml ? `
      <div class="reader-settings">
        <span class="sidebar-label">阅读设置</span>
        <div class="font-controls" role="group" aria-label="调整字号">
          <button type="button" class="font-button" data-font="dec" aria-label="减小字号">A−</button>
          <span class="font-size-label">正文</span>
          <button type="button" class="font-button" data-font="inc" aria-label="增大字号">A+</button>
        </div>
      </div>` : '';

    const summaryBlock = isEntry && entry.summary ? `
      <section class="summary-card">
        <div class="summary-head">
          <span class="summary-label">${icon('spark')} 中文速览</span>
          <span class="summary-source">自动摘录</span>
        </div>
        <p>${esc(entry.summary)}</p>
        <p class="summary-note">摘要自动摘录自译文，用于快速把握主题；完整论证请阅读正文。</p>
      </section>` : '';

    const noticeBlock = isUntranslated ? `
      <section class="notice-card">
        <div class="notice-icon">${icon('book')}</div>
        <div>
          <h2>此条目暂无中文正文</h2>
          <p>${entry.title_zh ? '词典已收录它的中文标题、作者与 SEP 链接；正文还没有被 SEP-CN 翻译。' : '词典已收录它的 SEP 标题与出处；正文还没有被 SEP-CN 翻译。'} 可以查看 SEP 英文原版，或者先从相关词条读起。</p>
          ${entry.source_url ? `<a class="text-link" href="${escAttr(entry.source_url)}" target="_blank" rel="noopener">阅读 SEP 英文原版 ${icon('external')}</a>` : ''}
        </div>
      </section>` : '';

    const collectionBlock = isCollection ? `
      <section class="notice-card">
        <div class="notice-icon">${icon('book')}</div>
        <div>
          <h2>这是一个专题目录页</h2>
          <p>它没有独立的正文，而是把一组相关的 SEP 条目聚在一起。可以从下面的子条目进入。</p>
        </div>
      </section>` : '';

    const aiBlock = isUntranslated ? `
      <section class="ai-reference-card" id="ai-reference-card">
        <div id="ai-reference-body"></div>
      </section>` : '';

    const childrenBlock = entry.children && entry.children.length ? `
      <section class="children-section">
        <div class="section-heading compact-heading">
          <div>
            <p class="eyebrow">SUB-ENTRIES</p>
            <h2>${isCollection ? '本专题包含' : '相关子条目'}</h2>
          </div>
          <span class="children-count">${entry.children.length} 篇</span>
        </div>
        <div class="children-grid">
          ${entry.children.map((c) => `
            <a class="child-card" href="/entry/${encodeURIComponent(c.slug)}">
              <span class="child-kind">${badge(c.kind)}</span>
              <span class="child-title">${esc(c.title_zh || c.title_en)}</span>
              <span class="child-en">${esc(c.title_zh ? c.title_en : '')}</span>
            </a>`).join('')}
        </div>
      </section>` : '';

    const aliasesBlock = entry.aliases && entry.aliases.length ? `
      <section class="aliases-block">
        <span class="aliases-label">异名 / 参见</span>
        <div class="alias-list">${entry.aliases.map((a) => `<span class="alias-chip">${esc(a)}</span>`).join('')}</div>
      </section>` : '';

    const relatedBlock = entry.related && entry.related.length ? `
      <section class="related-section">
        <div class="section-heading compact-heading">
          <div>
            <p class="eyebrow">RELATED ENTRIES</p>
            <h2>继续阅读</h2>
          </div>
        </div>
        <div class="related-grid">
          ${entry.related.map((r) => `
            <a class="related-card" href="/entry/${encodeURIComponent(r.slug)}">
              <span class="related-title">${esc(r.title_zh || r.title_en)}</span>
              <span class="related-en">${esc(r.title_zh ? r.title_en : '')}</span>
              ${r.summary ? `<span class="related-summary">${esc(r.summary)}</span>` : ''}
            </a>`).join('')}
        </div>
      </section>` : '';

    setPageTitle(titleZh);
    setMain(`
      <div class="page entry-page">
        <div class="entry-layout">
          <article class="entry-main">
            <nav class="breadcrumb" aria-label="面包屑">
              <a href="/">词典</a><span>/</span>
              ${entry.category ? `<a href="/browse?category=${encodeURIComponent(entry.category)}">${esc(entry.category)}</a><span>/</span>` : ''}
              <span class="current">${esc(titleZh)}</span>
            </nav>
            <header class="entry-header">
              <div class="entry-kicker">
                <span>${esc(entry.category || 'SEP')}</span>
                ${badge(entry.kind)}
                ${entry.has_math ? '<span class="badge badge-math">含公式</span>' : ''}
              </div>
              <h1>${esc(titleZh)}</h1>
              ${titleEn ? `<p class="entry-en-title">${esc(titleEn)}</p>` : ''}
              <div class="entry-byline">
                ${authors}
                ${metaBits.length ? `<span class="entry-meta">${metaBits.join(' · ')}</span>` : ''}
              </div>
              <div class="entry-actions">
                ${sourceLink}
                <button class="action-button ${bookmarkActive ? 'is-active' : ''}" type="button" data-bookmark="${escAttr(entry.slug)}" aria-pressed="${bookmarkActive}">
                  ${icon(bookmarkActive ? 'bookmark-filled' : 'bookmark')}<span>${bookmarkActive ? '已收藏' : '收藏'}</span>
                </button>
                <button class="action-button" type="button" data-copy-link>${icon('copy')}<span>复制链接</span></button>
              </div>
            </header>

            ${summaryBlock}
            ${noticeBlock}
            ${aiBlock}
            ${collectionBlock}

            ${hasHtml ? `
              <div class="article-body" id="article-body">${entry.html}</div>
              <div class="article-endnote">
                <span>中文译文来自 SEP-CN，机器翻译仅供参考。</span>
                ${entry.source_slug ? `<a href="${escAttr(entry.source_url)}" target="_blank" rel="noopener">引用或核对请回到 SEP 英文原版 ${icon('external')}</a>` : ''}
              </div>` : ''}

            ${childrenBlock}
            ${aliasesBlock}
            ${relatedBlock}
          </article>

          <aside class="entry-sidebar">
            ${hasHtml ? `<nav class="toc-card" id="toc-card" aria-label="本文目录">
              <span class="sidebar-label">本页目录</span>
              <div class="toc-list" id="toc-list"></div>
            </nav>` : ''}
            ${readingControl}
            <div class="meta-card">
              <span class="sidebar-label">条目信息</span>
              <dl class="meta-list">
                ${entry.authors ? `<div><dt>作者</dt><dd>${esc(entry.authors)}</dd></div>` : ''}
                ${entry.category ? `<div><dt>主题</dt><dd>${esc(entry.category)}</dd></div>` : ''}
                ${entry.published ? `<div><dt>首次发表</dt><dd>${esc(entry.published)}</dd></div>` : ''}
                ${entry.updated ? `<div><dt>修订</dt><dd>${esc(entry.updated)}</dd></div>` : ''}
                ${entry.reading_minutes ? `<div><dt>阅读时长</dt><dd>约 ${entry.reading_minutes} 分钟</dd></div>` : ''}
                <div><dt>类别</dt><dd>${esc(label(entry.kind))}</dd></div>
              </dl>
              ${entry.source_slug ? `<div class="citation-tools">
                <button class="text-link" type="button" data-copy-citation>${icon('copy')} 复制引用信息</button>
              </div>` : ''}
            </div>
            <button class="random-card" type="button" data-random>
              <span class="random-card-kicker">${icon('spark')} 随机一条</span>
              <span class="random-card-text">不知道读什么？让词典替你翻一页。</span>
            </button>
          </aside>
        </div>
      </div>`);

    setupAi(entry);
    if (hasHtml) {
      setupArticle(entry, seq);
    }
    refreshBookmarkButtons();

    // Direct fragment links, when present.
    if (location.hash) {
      const target = document.getElementById(location.hash.slice(1));
      if (target) target.scrollIntoView({ block: 'start' });
    }
  }

  function renderEntryNotFound(slug) {
    setPageTitle('未找到词条');
    setMain(`
      <div class="page narrow-page">
        <div class="empty-state">
          <p class="eyebrow">ENTRY NOT FOUND</p>
          <h1>没有找到“${esc(slug)}”</h1>
          <p>它可能被收录在另一个标题下。试试搜索词条名，或者从字母表浏览。</p>
          <div class="empty-actions">
            <button class="button primary" type="button" data-open-search>搜索词条</button>
            <a class="button ghost" href="/browse">浏览全部</a>
          </div>
        </div>
      </div>`);
  }

  function setupArticle(entry, seq) {
    const body = $('#article-body');
    if (!body) return;

    // Tables scroll horizontally rather than breaking the page.
    $$('table', body).forEach((table) => {
      const wrap = document.createElement('div');
      wrap.className = 'table-wrap';
      table.parentNode.insertBefore(wrap, table);
      wrap.appendChild(table);
    });

    // Lazy images and graceful fallback for external figures.
    $$('img', body).forEach((img) => {
      img.setAttribute('loading', 'lazy');
      img.setAttribute('decoding', 'async');
      img.addEventListener('error', () => {
        const fallback = document.createElement('span');
        fallback.className = 'image-missing';
        const alt = img.getAttribute('alt') || '';
        fallback.textContent = alt ? `[图片无法加载：${alt.slice(0, 80)}]` : '[图片无法加载]';
        img.replaceWith(fallback);
      });
    });

    setupTOC();
    applyReaderScale();

    if (entry.has_math) {
      ensureMathJax().then((mj) => {
        if (seq !== state.routeSeq) return;
        try {
          mj.typesetPromise([body]).catch(() => {});
        } catch (e) { /* ignore */ }
      }).catch(() => {});
    }
  }

  function setupTOC() {
    if (state.tocObserver) {
      state.tocObserver.disconnect();
      state.tocObserver = null;
    }
    const body = $('#article-body');
    const toc = $('#toc-list');
    if (!body || !toc) return;
    const headings = $$('h2, h3', body).filter((h) => {
      const text = (h.textContent || '').trim();
      return text && !TOC_EXCLUDE.test(text);
    });
    if (!headings.length) {
      toc.innerHTML = '<p class="toc-empty">本文没有分节。</p>';
      return;
    }
    const links = headings.map((h, i) => {
      if (!h.id) h.id = `section-${i + 1}`;
      const level = h.tagName === 'H2' ? 'toc-h2' : 'toc-h3';
      return `<a class="toc-link ${level}" href="#${escAttr(h.id)}" data-toc="${escAttr(h.id)}">${esc((h.textContent || '').trim())}</a>`;
    }).join('');
    toc.innerHTML = links;
    if (state.tocObserver) state.tocObserver.disconnect();
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (en.isIntersecting) {
          $$('.toc-link', toc).forEach((a) => a.classList.toggle('is-active', a.dataset.toc === en.target.id));
        }
      });
    }, { rootMargin: '-15% 0px -70% 0px', threshold: [0, 1] });
    headings.forEach((h) => observer.observe(h));
    state.tocObserver = observer;
  }

  // ------------------------------------------------------------------
  // About
  // ------------------------------------------------------------------
  async function renderAbout(seq) {
    setPageTitle('关于');
    setMain(loadingHtml());
    let meta;
    try { meta = await getMeta(); } catch (err) {
      if (seq === state.routeSeq) setMain(errorHtml(err.message));
      return;
    }
    if (seq !== state.routeSeq) return;
    setMain(`
      <div class="page about-page narrow-page">
        <header class="page-heading">
          <p class="eyebrow">ABOUT</p>
          <h1>关于这部词典</h1>
          <p class="lede">一个本地运行的 SEP 中文阅读器：数据来自公开项目，检索与阅读都在本机完成。</p>
        </header>

        <section class="prose">
          <h2>它是什么</h2>
          <p>这不是斯坦福哲学百科全书（SEP）的官方产品，也不是 SEP 的完整镜像。它把 SEP 的词条结构、作者与英文出处，与 SEP-CN 项目的中文译文放在同一个本地数据库里，再补上适合词典使用的按字母、按主题、标题/作者/全文检索和阅读界面。</p>
          <p>中文译文由 SEP-CN 项目提供，其中相当一部分是机器翻译，可能存在术语不统一、漏译或错译。遇到关键论证、引文和引用时，请以 SEP 英文原版为准。</p>

          <h2>覆盖范围</h2>
          <div class="about-stats">
            <div><strong>${fmt(meta.entry_count)}</strong><span>词典词条</span></div>
            <div><strong>${fmt(meta.translated_count)}</strong><span>篇有中文正文</span></div>
            <div><strong>${fmt(meta.official_count)}</strong><span>SEP 原条目</span></div>
            <div><strong>${fmt(meta.alias_count)}</strong><span>已解析异名</span></div>
          </div>
          <p>其中 ${fmt(meta.untranslated_count)} 个条目暂时没有中文正文（保留了中文标题或英文标题与 SEP 原文链接），${fmt(meta.collection_count)} 个是 SEP-CN 的专题目录页。专题目录页帮助按主题聚合条目，但不代表 SEP 原站存在一个独立的长词条。</p>

          <h2>数据与许可</h2>
          <ul>
            <li><strong>中文译文与词条结构：</strong><a href="https://github.com/Rivensa/SEP-CN" target="_blank" rel="noopener">Rivensa/SEP-CN</a>（BSD-3-Clause）。项目自身也注明其译文来源于 SEP 原文。</li>
            <li><strong>英文原条目、作者与链接：</strong><a href="https://plato.stanford.edu/" target="_blank" rel="noopener">Stanford Encyclopedia of Philosophy</a>。原条目版权属于各条目的作者，SEP 由斯坦福大学维护。</li>
            <li><strong>本词典的界面与本地检索：</strong>独立实现，数据快照与构建脚本保存在项目目录中。</li>
          </ul>
          <p>本项目只供本地学习、检索与个人阅读使用。SEP-CN 的许可证与 SEP 原作者的版权并不等同于“可以任意再分发全文”；如果你要公开部署或再发布，请先确认相关许可与引用要求。</p>

          <h2>如何使用</h2>
          <p>在任意页面按 <kbd>/</kbd> 或 <kbd>Ctrl</kbd>+<kbd>K</kbd> 打开搜索。搜索框会先给标题建议，按回车进入完整检索。词条页右侧会生成目录；中文正文较长时，可以用目录或页末的“继续阅读”在相关条目之间跳转。</p>
          <p>收藏与字号设置保存在你自己的浏览器 localStorage 中，不会上传。词典本身也不做访问统计。</p>

          <h2>AI 参考（可选）</h2>
          <p>对于暂无中文正文的待译词条，可以接入一个 OpenAI 兼容的 Chat Completions API，让它在不编造内容的前提下，根据 SEP 英文条目的开头写一段简短的中文参考。点击右上角的星形图标即可配置 Base URL、模型与 API Key。</p>
          <p>API Key 只保存在当前浏览器的 localStorage 中，不会写入词典数据库；生成内容会缓存到本地数据库，之后无需重复调用。AI 参考不是官方译文，也不替代 SEP 原文。</p>
          <p><button class="button ghost small" type="button" data-open-ai-settings>配置 AI API</button></p>

          <h2>本地运行</h2>
          <p>在项目目录中运行：</p>
          <pre><code>python server.py --open</code></pre>
          <p>然后打开 <code>http://127.0.0.1:8787/</code>。数据文件是 <code>data/sep.db</code>，重建时运行 <code>python -m sepdict.build</code>（需要 Python 3.10+ 及构建依赖）。</p>
          <p class="about-fine">内置数据快照构建于 ${esc((meta.built_at || '').replace('T', ' ').slice(0, 16))}。本页面不与网络同步；如需更新，请重新获取 SEP-CN 与 SEP 目录后重建数据库。</p>
        </section>
      </div>`);
  }

  // ------------------------------------------------------------------
  // Bookmarks
  // ------------------------------------------------------------------
  async function renderBookmarks(seq) {
    setPageTitle('我的收藏');
    main.innerHTML = loadingHtml('正在整理你的收藏…');
    const slugs = [...state.bookmarks];
    if (!slugs.length) {
      setMain(`
        <div class="page narrow-page">
          <div class="empty-state">
            <p class="eyebrow">BOOKMARKS</p>
            <h1>还没有收藏</h1>
            <p>在词条页点击“收藏”，它就会出现在这里。收藏只保存在当前浏览器中。</p>
            <div class="empty-actions">
              <a class="button primary" href="/">去首页看看</a>
              <button class="button ghost" type="button" data-open-search>搜索词条</button>
            </div>
          </div>
        </div>`);
      return;
    }
    const results = await Promise.allSettled(
      slugs.slice(0, 60).map((slug) => api(`/api/entry/${encodeURIComponent(slug)}`))
    );
    if (seq !== state.routeSeq && seq !== undefined) return;
    const items = results.filter((r) => r.status === 'fulfilled').map((r) => r.value);
    setMain(`
      <div class="page bookmarks-page">
        <header class="page-heading">
          <p class="eyebrow">YOUR BOOKMARKS</p>
          <h1>我的收藏</h1>
          <p class="lede">${items.length} 个词条 · 仅保存在当前浏览器</p>
        </header>
        ${items.length ? `
          <div class="result-list">
            ${items.map((item) => `
              <div class="bookmark-row" data-bookmark-row="${escAttr(item.slug)}">
                ${resultCard(item, '')}
                <button class="bookmark-remove" type="button" data-remove-bookmark="${escAttr(item.slug)}" aria-label="移除收藏">
                  ${icon('close')}
                </button>
              </div>`).join('')}
          </div>` : `
          <div class="empty-state compact">
            <p class="eyebrow">EMPTY</p>
            <h2>收藏夹是空的</h2>
            <p>去读几个词条，遇到想再看的就收藏起来。</p>
            <div class="empty-actions"><a class="button primary" href="/">回到首页</a></div>
          </div>`}
      </div>`);
  }

  // ------------------------------------------------------------------
  // Reading helpers
  // ------------------------------------------------------------------
  function applyReaderScale() {
    let scale = 1;
    try {
      scale = parseFloat(localStorage.getItem('sep-reader-scale') || '1') || 1;
    } catch (e) { scale = 1; }
    scale = Math.min(1.35, Math.max(0.85, scale));
    document.documentElement.style.setProperty('--reader-scale', String(scale));
  }

  function changeReaderScale(delta) {
    let scale = 1;
    try {
      scale = parseFloat(localStorage.getItem('sep-reader-scale') || '1') || 1;
    } catch (e) { scale = 1; }
    scale = Math.min(1.35, Math.max(0.85, Math.round((scale + delta) * 100) / 100));
    try { localStorage.setItem('sep-reader-scale', String(scale)); } catch (e) { /* ignore */ }
    document.documentElement.style.setProperty('--reader-scale', String(scale));
    showToast(`正文字号 ${Math.round(scale * 100)}%`);
  }

  function updateReadingChrome() {
    const isEntry = location.pathname.startsWith('/entry/');
    const bar = $('#reading-progress');
    const back = $('#back-to-top');
    if (!isEntry) {
      if (bar) bar.classList.remove('show');
      if (back) back.classList.remove('show');
      document.body.classList.remove('is-reading');
      return;
    }
    document.body.classList.add('is-reading');
    updateReadingProgress();
  }

  function updateReadingProgress() {
    const bar = $('#reading-progress span');
    const wrapper = $('#reading-progress');
    const article = $('.entry-main');
    const back = $('#back-to-top');
    if (!wrapper || !bar) return;
    if (!article) {
      wrapper.classList.remove('show');
      if (back) back.classList.remove('show');
      return;
    }
    wrapper.classList.add('show');
    const rect = article.getBoundingClientRect();
    const total = Math.max(1, article.offsetHeight - window.innerHeight + 160);
    const progress = Math.min(1, Math.max(0, -rect.top + 120) / total);
    bar.style.transform = `scaleX(${progress})`;
    if (back) back.classList.toggle('show', window.scrollY > 700);
  }

  async function ensureMathJax() {
    if (window.MathJax && typeof window.MathJax.typesetPromise === 'function') {
      return window.MathJax.startup && window.MathJax.startup.promise
        ? window.MathJax.startup.promise.then(() => window.MathJax)
        : Promise.resolve(window.MathJax);
    }
    if (ensureMathJax.promise) return ensureMathJax.promise;
    ensureMathJax.promise = new Promise((resolve, reject) => {
      if (!window.MathJax) {
        window.MathJax = {
          tex: { inlineMath: [['\\(', '\\)']], displayMath: [['\\[', '\\]']] },
          svg: { fontCache: 'global' },
          startup: { typeset: false },
        };
      }
      const script = document.createElement('script');
      script.src = '/static/mathjax/tex-svg.js';
      script.async = true;
      script.onload = () => {
        try {
          Promise.resolve(window.MathJax.startup.promise).then(() => resolve(window.MathJax));
        } catch (e) { reject(e); }
      };
      script.onerror = () => reject(new Error('MathJax failed to load'));
      document.head.appendChild(script);
    });
    return ensureMathJax.promise;
  }

  async function copyText(text, okMessage) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      if (okMessage) showToast(okMessage);
    } catch (e) {
      showToast('复制失败，请手动选择文本');
    }
  }

  function buildCitation(entry) {
    const authors = entry.authors || 'SEP-CN 项目';
    const year = (entry.published || '').match(/\d{4}/);
    const title = entry.title_zh && entry.title_en
      ? `${entry.title_zh} / ${entry.title_en}`
      : (entry.title_zh || entry.title_en || entry.slug);
    return `${authors}. ${year ? year[0] + '. ' : ''}“${title}.” Stanford Encyclopedia of Philosophy. ${entry.source_url || ''}（中文译文来自 SEP-CN，机器翻译）`;
  }

  // ------------------------------------------------------------------
  // Global events
  // ------------------------------------------------------------------
  function bindGlobalEvents() {
    document.addEventListener('click', (e) => {
      const link = e.target.closest('a');
      if (link) {
        if (e.defaultPrevented) return;
        if (link.target && link.target !== '_self') return;
        if (link.hasAttribute('download')) return;
        const href = link.getAttribute('href') || '';
        if (href.startsWith('/') && !href.startsWith('//')) {
          if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
          e.preventDefault();
          navigate(href);
          return;
        }
      }
      const aiSettings = e.target.closest('[data-open-ai-settings]');
      if (aiSettings) { e.preventDefault(); openAiSettings(); return; }
      const aiGenerate = e.target.closest('[data-ai-generate]');
      if (aiGenerate) {
        e.preventDefault();
        if (state.currentEntry) generateAiReference(state.currentEntry, { auto: false });
        else showToast('请先打开一个待译词条');
        return;
      }
      const aiRegenerate = e.target.closest('[data-ai-regenerate]');
      if (aiRegenerate) {
        e.preventDefault();
        if (state.currentEntry) generateAiReference(state.currentEntry, { force: true, auto: false });
        else showToast('请先打开一个待译词条');
        return;
      }
      const target = e.target.closest('[data-open-search]');
      if (target) { e.preventDefault(); openSearchDialog(); return; }
      const term = e.target.closest('[data-search-term]');
      if (term) {
        e.preventDefault();
        navigate(`/search?q=${encodeURIComponent(term.dataset.searchTerm)}`);
        return;
      }
      const random = e.target.closest('[data-random]');
      if (random) {
        e.preventDefault();
        api('/api/random?kind=entry')
          .then((item) => { if (item.slug) navigate(`/entry/${encodeURIComponent(item.slug)}`); })
          .catch(() => showToast('随机条目暂时不可用'));
        return;
      }
      const reload = e.target.closest('[data-reload]');
      if (reload) { e.preventDefault(); handleRoute(); return; }
      const bookmark = e.target.closest('[data-bookmark]');
      if (bookmark) {
        e.preventDefault();
        toggleBookmark(bookmark.dataset.bookmark);
        return;
      }
      const remove = e.target.closest('[data-remove-bookmark]');
      if (remove) {
        e.preventDefault();
        const slug = remove.dataset.removeBookmark;
        state.bookmarks.delete(slug);
        saveBookmarks();
        showToast('已从收藏中移除');
        const row = remove.closest('[data-bookmark-row]');
        if (row) row.remove();
        if (!state.bookmarks.size) renderBookmarks();
        refreshBookmarkButtons();
        return;
      }
      const font = e.target.closest('[data-font]');
      if (font) {
        e.preventDefault();
        changeReaderScale(font.dataset.font === 'inc' ? 0.05 : -0.05);
        return;
      }
      const copyLink = e.target.closest('[data-copy-link]');
      if (copyLink) {
        e.preventDefault();
        copyText(location.href, '链接已复制');
        return;
      }
      const copyCite = e.target.closest('[data-copy-citation]');
      if (copyCite) {
        e.preventDefault();
        const slug = location.pathname.split('/').filter(Boolean).pop();
        api(`/api/entry/${encodeURIComponent(slug)}`)
          .then((entry) => copyText(buildCitation(entry), '引用信息已复制'))
          .catch(() => showToast('引用信息暂时不可用'));
        return;
      }
    });

    document.addEventListener('submit', (e) => {
      if (e.target.closest('#ai-settings-form')) {
        saveAiSettings(e);
        return;
      }
      const form = e.target.closest('form[data-search-form]');
      if (!form) return;
      e.preventDefault();
      const input = form.querySelector('input[name="q"]');
      const q = (input?.value || '').trim();
      if (!q) { input?.focus(); return; }
      const translated = form.querySelector('input[name="translated"]')?.checked;
      navigate(`/search?q=${encodeURIComponent(q)}${translated ? '&translated=1' : ''}`);
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'k' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        openSearchDialog();
        return;
      }
      if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        const t = e.target;
        const tag = (t && t.tagName) || '';
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
        if (searchDialog && searchDialog.open) return;
        e.preventDefault();
        openSearchDialog();
      }
    });

    $('#open-search')?.addEventListener('click', () => openSearchDialog());
    $('#open-ai-settings')?.addEventListener('click', () => openAiSettings());
    $('#ai-settings-close')?.addEventListener('click', closeAiSettings);
    $('#ai-settings-cancel')?.addEventListener('click', closeAiSettings);
    $('#ai-preset')?.addEventListener('change', applyAiPreset);
    const aiDialog = $('#ai-settings-dialog');
    aiDialog?.addEventListener('click', (e) => {
      if (e.target === aiDialog) closeAiSettings();
    });
    $('#theme-toggle')?.addEventListener('click', toggleTheme);
    $('#back-to-top')?.addEventListener('click', () => window.scrollTo({ top: 0, behavior: 'smooth' }));

    const onScroll = () => {
      if (!location.pathname.startsWith('/entry/')) return;
      updateReadingProgress();
    };
    let ticking = false;
    window.addEventListener('scroll', () => {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(() => {
        ticking = false;
        onScroll();
      });
    }, { passive: true });
    window.addEventListener('resize', onScroll);
    window.addEventListener('popstate', handleRoute);
  }

  // ------------------------------------------------------------------
  // Boot
  // ------------------------------------------------------------------
  function init() {
    loadBookmarks();
    loadAiConfig();
    applyReaderScale();
    bindGlobalEvents();
    bindOverlay();
    const initialTheme = document.documentElement.dataset.theme || 'light';
    applyTheme(initialTheme);
    getMeta().catch(() => {});
    handleRoute();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();

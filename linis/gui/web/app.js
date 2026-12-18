/* Linis desktop app — page logic.
 *
 * Talks to Python ONLY through window.pywebview.api.<method>(...) (see ../API.md).
 * Safety lives in Python: this page never sends a path to delete, only app names,
 * modes, IDs and the word the user typed.
 *
 * Every piece of text that comes from Python (paths, names, summaries) is put into
 * the DOM with textContent (via h()) — never innerHTML. The only innerHTML uses are
 * constant SVG icons and the chat markdown renderer, which escapes first.
 */
'use strict';

(() => {
  // ================================================================== helpers
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const PROPS = new Set(['disabled', 'checked', 'hidden', 'value', 'selected', 'readOnly', 'indeterminate']);

  /** Build an element. Strings become text nodes (safe). `html` is for constant markup only. */
  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v === undefined || v === null) continue;
        if (k === 'class') n.className = v;
        else if (k === 'text') n.textContent = String(v);
        else if (k === 'html') n.innerHTML = v;
        else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v);
        else if (k === 'style' && typeof v === 'object') Object.assign(n.style, v);
        else if (PROPS.has(k)) n[k] = v;
        else if (v === false) continue;
        else n.setAttribute(k, v === true ? '' : String(v));
      }
    }
    add(n, kids);
    return n;
  }

  function add(n, kids) {
    for (const k of kids) {
      if (k === null || k === undefined || k === false) continue;
      if (Array.isArray(k)) add(n, k);
      else if (k instanceof Node) n.appendChild(k);
      else n.appendChild(document.createTextNode(String(k)));
    }
    return n;
  }

  function clear(n, ...kids) {
    n.replaceChildren();
    return add(n, kids);
  }

  function escapeHTML(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  /** Same as linis.core.summarize.size_text: 1024-based, B without decimals, others 1 decimal. */
  function size(n) {
    if (n === null || n === undefined || isNaN(n)) return '—';
    let v = Number(n);
    for (const u of ['B', 'KB', 'MB', 'GB']) {
      if (Math.abs(v) < 1024) return u === 'B' ? `${Math.round(v)} B` : `${v.toFixed(1)} ${u}`;
      v /= 1024;
    }
    return `${v.toFixed(1)} TB`;
  }

  function sum(list, key = 'size') {
    return (list || []).reduce((a, x) => a + (Number(x?.[key]) || 0), 0);
  }

  function plural(n, one, many) { return `${n} ${n === 1 ? one : (many || one + 's')}`; }

  function ago(ts) {
    if (!ts) return '—';
    const s = Date.now() / 1000 - ts;
    if (s < 90) return 'just now';
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    const d = new Date(ts * 1000), now = new Date();
    if (d.toDateString() === now.toDateString()) return 'today';
    const days = s / 86400;
    if (days < 2) return 'yesterday';
    if (days < 60) return `${Math.floor(days)} days ago`;
    if (days < 730) return `${Math.floor(days / 30)} months ago`;
    return `${Math.floor(days / 365)} years ago`;
  }

  function dateText(ts) {
    if (!ts) return '';
    return new Date(ts * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  }

  function duration(sec) {
    sec = Math.max(0, Math.round(sec));
    const m = Math.floor(sec / 60), s = sec % 60;
    return m ? `${m}:${String(s).padStart(2, '0')}` : `${s}s`;
  }

  function reasonsText(r) {
    if (Array.isArray(r)) return r.map(String).join('; ');
    return String(r ?? '');
  }

  const tick = () => new Promise(r => setTimeout(r, 0));

  // ================================================================== icons (constant markup)
  const SVG = (body, extra = '') =>
    `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" ${extra}>${body}</svg>`;
  const ICON = {
    archive: SVG('<rect x="4" y="4" width="16" height="5" rx="1.5"/><path d="M5.5 9v9.5A1.5 1.5 0 0 0 7 20h10a1.5 1.5 0 0 0 1.5-1.5V9"/><path d="M10 13h4"/>'),
    grid: SVG('<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>'),
    folder: SVG('<path d="M3 7.5A1.5 1.5 0 0 1 4.5 6H9l2 2h8.5A1.5 1.5 0 0 1 21 9.5v8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/>'),
    file: SVG('<path d="M14 3H7a1.5 1.5 0 0 0-1.5 1.5v15A1.5 1.5 0 0 0 7 21h10a1.5 1.5 0 0 0 1.5-1.5V7.5z"/><path d="M14 3v4.5h4.5"/>'),
    lock: SVG('<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>'),
    close: SVG('<path d="M6 6l12 12M18 6L6 18"/>'),
    up: SVG('<path d="M12 19V5M5 12l7-7 7 7"/>'),
    refresh: SVG('<path d="M20 11a8 8 0 0 0-14.3-4.9L4 8"/><path d="M4 4v4h4"/><path d="M4 13a8 8 0 0 0 14.3 4.9L20 16"/><path d="M20 20v-4h-4"/>'),
    send: SVG('<path d="M5 12h13M13 6l6 6-6 6"/>'),
    open: SVG('<path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10"/>'),
    broom: SVG('<path d="M19 4l-7 7"/><path d="M9.5 9.5l5 5-3 5.5c-3 0-6.5-2.5-7.5-7.5z"/><path d="M8 17l2-3"/>'),
    check: SVG('<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
    bin: SVG('<path d="M4 7h16M10 11v6M14 11v6"/><path d="M6 7l1 12.5A1.5 1.5 0 0 0 8.5 21h7a1.5 1.5 0 0 0 1.5-1.5L18 7M9 7V4.5h6V7"/>'),
    clock: SVG('<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>'),
    shot: SVG('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 15l5-4 4 3 3-2 6 4"/><circle cx="15.5" cy="9.5" r="1.5"/>'),
    download: SVG('<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>'),
    video: SVG('<rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10.5l5-3v9l-5-3z"/>'),
    picture: SVG('<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M4 16l4.5-4 4 3.5 3-2.5 4.5 4"/><circle cx="9" cy="9" r="1.3"/>'),
    music: SVG('<path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/>'),
  };
  const icon = (name, cls = '') => h('span', { class: `ico ${cls}`, html: ICON[name] });

  /* Real icons: Python reads them from Windows (the app's own icon, the folder's shell icon)
   * and hands back file URIs. Until one arrives, or if there is none, a glyph or letter shows. */
  function setTileIcon(t, uri) {
    if (!uri) return;
    const im = h('img', { src: uri, alt: '', draggable: 'false' });
    im.onload = () => { t.classList.add('img'); t.replaceChildren(im); };
  }

  /** An icon tile. fb: { glyph: 'folder' } or { letter: 'S' }. kind + key: fetch the real icon later. */
  function iconTile(uri, fb = {}, { cls = 'small', kind = null, key = null } = {}) {
    const t = h('span', { class: `tile ${cls}${fb.letter ? ' letter' : ''}`, 'aria-hidden': 'true' });
    if (fb.letter) t.textContent = fb.letter; else t.innerHTML = ICON[fb.glyph] || ICON.folder;
    if (uri) setTileIcon(t, uri);
    else if (kind && key) { t.dataset.iconKind = kind; t.dataset.iconKey = key; }
    return t;
  }
  const appLetter = name => ({ letter: String(name || '?').trim().charAt(0).toUpperCase() || '?' });

  /** Ask Python once for every tile under root still waiting for its real icon. Never blocks the page. */
  async function fillIcons(root) {
    const by = { app: new Map(), folder: new Map() };
    root.querySelectorAll('[data-icon-key]').forEach(t => {
      const m = by[t.dataset.iconKind];
      if (!m) return;
      if (!m.has(t.dataset.iconKey)) m.set(t.dataset.iconKey, []);
      m.get(t.dataset.iconKey).push(t);
    });
    for (const [kind, m] of Object.entries(by)) {
      const keys = [...m.keys()];
      for (let i = 0; i < keys.length; i += 300) {
        const r = await callRaw('icons', kind, keys.slice(i, i + 300));
        if (!r || r.error) return;
        Object.entries(r.icons || {}).forEach(([k, uri]) => (m.get(k) || []).forEach(t => {
          delete t.dataset.iconKey; setTileIcon(t, uri);
        }));
      }
    }
  }

  // ================================================================== API bridge
  function api() {
    return window.pywebview && window.pywebview.api;
  }

  /** Raw call: returns the JSON or {error}. Never throws. */
  async function callRaw(method, ...args) {
    const a = api();
    if (!a || typeof a[method] !== 'function') {
      return { error: `Linis isn't ready yet (${method} is not available). Try again in a moment.` };
    }
    mascot.before(method);
    let r;
    try {
      r = (await a[method](...args)) ?? {};
    } catch (e) {
      r = { error: `Something went wrong talking to Linis: ${e && e.message ? e.message : e}` };
    }
    mascot.after(method, r);
    return r;
  }

  /** Call and show {error} as a toast. Returns null on error. */
  async function call(method, ...args) {
    const r = await callRaw(method, ...args);
    if (r && r.error) {
      toast(String(r.error), 'error');
      return null;
    }
    return r;
  }

  // ================================================================== toasts
  function toast(text, kind = 'info', ms) {
    const box = $('#toasts');
    const t = h('div', { class: `toast ${kind}`, role: kind === 'error' ? 'alert' : 'status' },
      h('div', { text }),
      h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Dismiss', html: ICON.close, onclick: () => t.remove() }));
    box.appendChild(t);
    if (kind === 'error') mascot.flash('oops');
    else if (kind === 'ok') mascot.flash('done');
    while (box.children.length > 5) box.firstChild.remove();
    setTimeout(() => t.remove(), ms || (kind === 'error' ? 9000 : 5500));
  }

  // ================================================================== modal
  const modalStack = [];

  /**
   * Open a dialog. Returns a controller:
   *   body, setTitle(t), set(...nodes), buttons([{label, kind, onClick, disabled, left}]) -> [btn],
   *   setBusy(bool), close(), closed (Promise)
   */
  function openModal({ title = '', wide = false, label } = {}) {
    const id = 'm' + Math.random().toString(36).slice(2, 8);
    const titleEl = h('h2', { id: id + '-t', text: title });
    const closeBtn = h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Close', html: ICON.close });
    const stepsEl = h('ol', { class: 'steps', hidden: true, 'aria-label': 'Steps' });
    const body = h('div', { class: 'modal-body', id: id + '-b' });
    const foot = h('div', { class: 'modal-foot' });
    const box = h('div', {
      class: 'modal' + (wide ? ' wide' : ''), role: 'dialog', 'aria-modal': 'true',
      'aria-labelledby': id + '-t', 'aria-describedby': id + '-b', 'aria-label': label,
    }, h('div', { class: 'modal-head' }, titleEl, closeBtn), stepsEl, body, foot);
    const back = h('div', { class: 'modal-backdrop' }, box);
    const prevFocus = document.activeElement;
    let busy = false, done = false, resolveClosed;
    const closed = new Promise(r => { resolveClosed = r; });

    const ctl = {
      body, box, foot,
      onClose: null,
      get busy() { return busy; },
      setTitle(t) { titleEl.textContent = t; },
      steps(list, current) {
        // list: [{label, skip}]
        stepsEl.hidden = !list;
        if (!list) return;
        clear(stepsEl, list.map((s, i) => h('li', {
          class: (i < current ? 'done' : i === current ? 'current' : '') + (s.skip ? ' skip' : ''),
          'aria-current': i === current ? 'step' : false,
        }, `${i + 1}. ${s.label}`)));
      },
      set(...nodes) {
        clear(body, nodes);
        body.scrollTop = 0;
      },
      buttons(list) {
        const out = list.map(b => {
          const btn = h('button', {
            type: 'button', class: `btn ${b.kind || ''} ${b.left ? 'left' : ''}`, disabled: !!b.disabled,
            onclick: () => { if (!btn.disabled) b.onClick && b.onClick(btn); },
          }, b.label);
          return btn;
        });
        clear(foot, out);
        foot.hidden = out.length === 0;
        setTimeout(() => { if (!done && !box.contains(document.activeElement)) ctl.focus(); }, 0);
        return out;
      },
      setBusy(b) {
        busy = !!b;
        closeBtn.disabled = busy;
        closeBtn.style.visibility = busy ? 'hidden' : '';
        $$('button', foot).forEach(x => {
          if (busy) { x.dataset.wasDisabled = x.disabled ? '1' : ''; x.disabled = true; }
          else if ('wasDisabled' in x.dataset) { x.disabled = x.dataset.wasDisabled === '1'; delete x.dataset.wasDisabled; }
        });
      },
      focus() {
        // Never auto-focus the typed "delete" box or a danger button: the safe choice gets focus.
        const order = ['[data-autofocus]', 'input[type="radio"]:checked:not([disabled])',
          '.modal-foot .btn.primary:not([disabled])', '.modal-foot button:not(.danger):not([disabled])'];
        let f = null;
        for (const s of order) { f = box.querySelector(s); if (f) break; }
        f = f || closeBtn;
        f && f.focus();
      },
      close(value) {
        if (done) return;
        done = true;
        back.remove();
        const i = modalStack.indexOf(ctl);
        if (i >= 0) modalStack.splice(i, 1);
        if (prevFocus && document.contains(prevFocus)) prevFocus.focus();
        ctl.onClose && ctl.onClose(value);
        resolveClosed(value);
      },
      closed,
    };

    closeBtn.addEventListener('click', () => { if (!busy) ctl.close(); });
    back.addEventListener('mousedown', e => { if (e.target === back && !busy) ctl.close(); });
    $('#modals').appendChild(back);
    modalStack.push(ctl);
    setTimeout(() => ctl.focus(), 30);
    return ctl;
  }

  function topModal() { return modalStack[modalStack.length - 1]; }

  document.addEventListener('keydown', e => {
    const m = topModal();
    if (m) {
      if (e.key === 'Escape') {
        e.preventDefault();
        if (!m.busy) m.close();
      } else if (e.key === 'Tab') {
        const f = $$('button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select, [tabindex]:not([tabindex="-1"]), a[href]', m.box)
          .filter(x => x.offsetParent !== null || x === document.activeElement);
        if (!f.length) { e.preventDefault(); return; }
        const first = f[0], last = f[f.length - 1];
        if (!m.box.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
        else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
      return;
    }
    if (e.key === 'Escape' && drawer.isOpen()) { e.preventDefault(); drawer.close(); return; }
    // Ctrl+1..7 switches pages
    if (e.ctrlKey && !e.altKey && !e.shiftKey && /^[1-7]$/.test(e.key)) {
      e.preventDefault();
      go(PAGE_ORDER[Number(e.key) - 1]);
    }
  });

  /** Yes/No dialog. Resolves true/false. */
  function confirmDialog({ title, message, detail, ok = 'OK', cancel = 'Cancel', danger = false, extra }) {
    const m = openModal({ title });
    m.set(
      message ? h('p', { text: message }) : null,
      detail ? h('p', { class: 'path', text: detail }) : null,
      extra || null);
    let answer = false;
    m.buttons([
      { label: cancel, onClick: () => m.close() },
      { label: ok, kind: danger ? 'danger' : 'primary', onClick: () => { answer = true; m.close(); } },
    ]);
    return m.closed.then(() => answer);
  }

  /** A text input that must equal "delete". Returns {wrap, input}. onChange(isOk). */
  function typedDelete(onChange, labelText = 'Type delete to confirm') {
    const input = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: 'delete', 'aria-label': labelText });
    input.addEventListener('input', () => onChange(input.value.trim().toLowerCase() === 'delete'));
    const wrap = h('label', { class: 'typed' }, h('span', { text: labelText }), input);
    return { wrap, input, ok: () => input.value.trim().toLowerCase() === 'delete' };
  }

  /** A text input that must equal the app's exact name (programming tools). Never auto-focused. */
  function typedName(name, onChange) {
    const label = `Type ${name} to continue`;
    const input = h('input', { type: 'text', class: 'wide', autocomplete: 'off', spellcheck: 'false', placeholder: name, 'aria-label': label });
    const ok = () => input.value.trim() === name;
    input.addEventListener('input', () => onChange(ok()));
    const wrap = h('label', { class: 'typed' }, h('span', {}, 'Type ', h('b', { text: name }), ' to continue'), input);
    return { wrap, input, ok, value: () => input.value.trim() };
  }

  /** Can the "Remove app" path start for this plan/app? Programming tools only after the typed name. */
  function canRemove(p) {
    return !!(p.can_uninstall || (p.dev_tool && !p.hard_block && p.has_uninstaller));
  }

  /** Permanently-delete dialog. Resolves "delete" (typed) or null. */
  function typedDeleteDialog({ title, message, items, okLabel = 'Delete permanently' }) {
    const m = openModal({ title });
    let btns;
    const td = typedDelete(okv => { btns[1].disabled = !okv; });
    m.set(
      h('p', { text: message }),
      items || null,
      h('div', { class: 'note red' }, h('strong', { text: 'This can\'t be undone. ' }), 'The files are gone for good, not moved anywhere.'),
      td.wrap);
    let answer = null;
    btns = m.buttons([
      { label: 'Cancel', onClick: () => m.close() },
      { label: okLabel, kind: 'danger', disabled: true, onClick: () => { if (td.ok()) { answer = 'delete'; m.close(); } } },
    ]);
    td.input.addEventListener('keydown', e => { if (e.key === 'Enter' && td.ok()) { answer = 'delete'; m.close(); } });
    setTimeout(() => td.input.focus(), 40);
    return m.closed.then(() => answer);
  }

  function spinnerLine(text) {
    return h('div', { class: 'loading', role: 'status' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), h('span', { text }));
  }

  function pathList(items, { cls = '', showSize = true, reasonKey = null, max = 400 } = {}) {
    const list = h('ul', { class: `plist ${cls}` });
    (items || []).slice(0, max).forEach(it => {
      list.appendChild(h('li', { class: reasonKey ? 'dim' : '' },
        h('span', { class: 'path', text: it.path ?? it.name ?? '' }),
        showSize ? h('span', { class: 'num', text: size(it.size) }) : h('span'),
        reasonKey && it[reasonKey] ? h('span', { class: 'why', text: String(it[reasonKey]) }) : null));
    });
    if ((items || []).length > max) list.appendChild(h('li', { class: 'dim' }, h('span', { class: 'muted', text: `…and ${items.length - max} more` }), h('span')));
    return list;
  }

  // ================================================================== state + router
  const state = {
    page: 'overview',
    version: '',
    scanning: false,
    scanStarted: 0,
    overview: null,
    storage: { report: null, folder: null, loading: false },
    apps: { data: null, q: '', sort: 'total', dir: -1, selected: null },
    clean: { items: null, filters: { high: true, medium: true, low: false } },
    bin: { filter: null },
    screens: { status: null, list: null, tag: null, q: '', progress: null, watching: false, sel: null },
    // Temporary files & caches (top of the Clean page). Ids only ever go back to Python.
    temp: {
      plan: null, loaded: false, open: false, settings: null, days: 7, dest: 'permanent',
      sel: new Set(), restSel: true, sort: 'size', scan: null, clean: null, autoConfirm: false,
      caches: null, cachesLoading: false, cacheSel: {}, cacheOpts: {}, cacheOpen: {}, cacheJob: null,
    },
    // Big hidden files (Clean page, below Temporary files & caches). Keys and action ids only.
    hidden: { data: null, loading: false, loaded: false, job: null, last: null },
    chatBusy: false,
  };

  const PAGE_ORDER = ['overview', 'storage', 'apps', 'clean', 'screens', 'bin', 'chat'];
  const PAGES = {
    overview: { load: loadOverview },
    storage: { load: loadStorage },
    apps: { load: loadApps },
    clean: { load: loadClean },
    screens: { load: loadScreens },
    bin: { load: loadBin },
    chat: { load: loadChat },
  };

  function go(page, params = {}) {
    if (!PAGES[page]) return;
    if (page !== 'apps') drawer.close();
    if (page !== 'screens') state.screens.sel = null;     // leaving the page ends select mode
    if (page !== 'overview') { mascot.dock(null); mascot.hint(); }   // back to floating where the user left him
    state.page = page;
    $$('.nav button').forEach(b => {
      if (b.dataset.page === page) b.setAttribute('aria-current', 'page');
      else b.removeAttribute('aria-current');
    });
    moveGlider();
    PAGE_ORDER.forEach(p => { $(`#page-${p}`).hidden = p !== page; });
    $('#main').scrollTop = 0;
    PAGES[page].load(params);
  }

  /** Slide the bubble in the top nav behind the current page's button. */
  function moveGlider() {
    const glider = $('.nav-glider');
    const b = $('.nav button[aria-current="page"]');
    if (!glider || !b) return;
    const nav = b.parentElement;
    const r = b.getBoundingClientRect(), n = nav.getBoundingClientRect();
    glider.style.width = `${r.width}px`;
    glider.style.transform = `translateX(${r.left - n.left - nav.clientLeft}px)`;
    if (!glider.classList.contains('ready')) {
      // first placement: appear in place instead of sliding in from the left
      requestAnimationFrame(() => glider.classList.add('ready'));
    }
  }

  function pageHead(id, title, sub, ...right) {
    return h('div', { class: 'page-head' },
      h('div', {}, h('h1', { id, text: title }), sub ? h('div', { class: 'page-sub', text: sub }) : null),
      h('div', { class: 'spacer' }),
      ...right);
  }

  async function refreshBadges() {
    const o = await callRaw('overview');
    if (o && !o.error) {
      state.overview = o;
      setVersion(o.version);
      const nb = $('#nav-ticked');
      if (o.ticked && o.ticked.count) { nb.hidden = false; nb.textContent = o.ticked.count; nb.setAttribute('aria-label', `${o.ticked.count} ticked`); }
      else nb.hidden = true;
    }
  }

  function setVersion(v) {
    if (!v) return;
    state.version = v;   // kept in state only; the window shows no version label
  }

  // ================================================================== scan (shared)
  let scanTimer = null;
  async function runScan() {
    if (state.scanning) return;
    state.scanning = true;
    state.scanStarted = Date.now();
    $('#scan-live').classList.add('on');
    updateScanUI();
    scanTimer = setInterval(updateScanUI, 1000);
    const r = await call('scan');
    state.scanning = false;
    clearInterval(scanTimer);
    $('#scan-live').classList.remove('on');
    if (r) {
      toast(`Scan finished: ${Number(r.files || 0).toLocaleString()} files looked at in ${duration(r.seconds || 0)}. ` +
        `${plural(r.suggestions || 0, 'suggestion')}.`, 'ok');
    }
    refreshBadges();
    if (state.page === 'overview' || state.page === 'clean') PAGES[state.page].load({});
    else updateScanUI();
  }

  function updateScanUI() {
    $$('[data-scan-btn]').forEach(b => {
      b.disabled = state.scanning;
      clear(b, state.scanning ? [h('span', { class: 'spinner', 'aria-hidden': 'true' }), 'Scanning…'] : ['Scan now']);
    });
    $$('[data-scan-state]').forEach(s => {
      if (state.scanning) {
        clear(s, h('span', { class: 'spinner', 'aria-hidden': 'true' }),
          h('span', { text: `Scanning your folders… ${duration((Date.now() - state.scanStarted) / 1000)} — this can take a few minutes. It only reads, nothing is changed.` }));
      }
    });
  }

  // ================================================================== OVERVIEW
  async function loadOverview() {
    const root = $('#page-overview');
    if (!state.overview) clear(root, pageHead('h-overview', 'Overview'), spinnerLine('Looking at your laptop…'));
    const o = await call('overview');
    if (!o) {
      if (!state.overview) clear(root, pageHead('h-overview', 'Overview'), h('div', { class: 'empty', text: 'Couldn\'t load the overview.' }),
        h('div', { style: { textAlign: 'center' } }, h('button', { class: 'btn', type: 'button', onclick: () => loadOverview() }, 'Try again')));
      return;
    }
    state.overview = o;
    setVersion(o.version);
    refreshBadgeFrom(o);
    if (state.page !== 'overview') return;
    renderOverview(o);
  }

  function refreshBadgeFrom(o) {
    const nb = $('#nav-ticked');
    if (o.ticked && o.ticked.count) { nb.hidden = false; nb.textContent = o.ticked.count; nb.setAttribute('aria-label', `${o.ticked.count} ticked`); }
    else nb.hidden = true;
  }

  /** A ring showing how full something is (0..100). The words inside carry the value. */
  function ring(pct, label, cls = '') {
    const r = 62, round = 2 * Math.PI * r;
    return h('div', { class: `ring ${cls}`, role: 'img', 'aria-label': label },
      h('span', { 'aria-hidden': 'true', html: `<svg viewBox="0 0 140 140"><circle class="track" cx="70" cy="70" r="${r}"/><circle class="value" cx="70" cy="70" r="${r}" stroke-dasharray="${(round * pct / 100).toFixed(1)} ${round.toFixed(1)}"/></svg>` }),
      h('div', { class: 'ring-text', 'aria-hidden': 'true' }, h('b', { text: `${pct.toFixed(0)}%` }), h('span', { text: 'used' })));
  }

  /* Chart colours come from --c1..--c6 in app.css; the black and white theme swaps them for greys. */
  const SHADES = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)', 'var(--c6)'];

  /** A donut with a legend. parts: [{ label, value, sub? }]. Small slices are kept but drawn thin. */
  function donut(parts, center, label) {
    const all = parts.map((p, i) => ({ ...p, c: p.color || SHADES[i % SHADES.length] })).filter(p => p.value > 0);  // a slice keeps its colour even if another is empty
    const total = all.reduce((a, p) => a + p.value, 0) || 1;
    const r = 54, round = 2 * Math.PI * r;
    let at = 0;
    const arcs = all.map((p, i) => {
      const len = (p.value / total) * round;
      const gap = all.length > 1 ? Math.min(3, len / 3) : 0;
      const s = `<circle cx="70" cy="70" r="${r}" stroke="${p.c}" stroke-dasharray="${Math.max(0, len - gap).toFixed(2)} ${round.toFixed(2)}" stroke-dashoffset="${(-at).toFixed(2)}"/>`;
      at += len;
      return s;
    }).join('');
    return h('div', { class: 'donut-wrap' },
      h('div', { class: 'donut', role: 'img', 'aria-label': label },
        h('span', { 'aria-hidden': 'true', html: `<svg viewBox="0 0 140 140"><circle class="track" cx="70" cy="70" r="${r}"/>${arcs}</svg>` }),
        center ? h('div', { class: 'ring-text', 'aria-hidden': 'true' }, h('b', { text: center[0] }), h('span', { text: center[1] })) : null),
      h('ul', { class: 'legend' }, all.map((p, i) => h('li', {},
        h('i', { style: { background: p.c }, 'aria-hidden': 'true' }),
        h('span', { class: 'legend-label' }, p.label, p.sub ? h('span', { class: 'sub', text: p.sub }) : null),
        h('span', { class: 'num', text: size(p.value) }),
        h('span', { class: 'num muted', text: `${Math.round((p.value / total) * 100)}%` })))));
  }

  /** A thin bar for "how big next to the biggest". */
  const meter = (n, max) => h('div', { class: 'meter', 'aria-hidden': 'true' }, h('span', { style: { width: `${max > 0 ? Math.max(2, (n / max) * 100) : 0}%` } }));

  const baseName = p => String(p || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop() || String(p || '');
  const FILE_GLYPH = [
    [/\.(mp4|mkv|mov|avi|wmv|webm)$/i, 'video'], [/\.(png|jpe?g|gif|bmp|webp|heic)$/i, 'picture'],
    [/\.(mp3|wav|flac|m4a|ogg)$/i, 'music'], [/\.(exe|msi|msix|appx)$/i, 'download'],
    [/\.(zip|rar|7z|tar|gz|iso|cab)$/i, 'archive'],
  ];
  const fileGlyph = name => (FILE_GLYPH.find(([re]) => re.test(name)) || [null, 'file'])[1];

  function statCard(glyph, label, big, sub, more, ...actions) {
    return h('div', { class: 'card stat' },
      h('span', { class: 'tile', 'aria-hidden': 'true', html: ICON[glyph] }),
      h('div', { class: 'stat-body' },
        h('div', { class: 'stat-label', text: label }),
        h('div', { class: 'big', text: big }),
        h('div', { class: 'stat-sub', text: sub }),
        more,
        h('div', { class: 'stat-actions' }, actions)));
  }

  const FOLDER_GLYPH = { downloads: 'download', videos: 'video', pictures: 'picture', screenshots: 'shot', music: 'music', documents: 'file' };

  function renderOverview(o) {
    const root = $('#page-overview');
    const d = o.disk || {};
    const pct = d.total ? Math.min(100, (d.used / d.total) * 100) : 0;
    const sg = o.suggestions || {};
    const allBytes = ['high', 'medium', 'low'].reduce((a, k) => a + (sg[k]?.bytes || 0), 0);
    const tk = o.ticked || { count: 0, bytes: 0 };
    const bin = o.bin || { linis_bytes: 0, batches: 0 };
    const drive = `Drive ${d.drive || 'C:'}`;

    const slot = h('div', { class: 'mascot-dock' });
    const bd = Array.isArray(d.breakdown) ? d.breakdown : [];
    const tone = pct > 95 ? 'full' : pct > 85 ? 'high' : '';
    const pctOf = n => d.total ? (n / d.total) * 100 : 0;
    const segs = bd.map((g, i) => ({ ...g, c: SHADES[i % SHADES.length] }));
    const dbar = h('div', { class: 'dbar', role: 'img', 'aria-label': `${drive} usage by group` },
      segs.length ? segs.map(g => h('span', { style: { width: `${pctOf(g.bytes)}%`, background: g.c }, title: `${g.label}: ${size(g.bytes)}` }))
        : h('span', { class: 'plain', style: { width: `${pct}%` } }));
    const legend = segs.length ? h('ul', { class: 'dlegend' }, segs.map(g => h('li', {},
      h('button', { class: 'dleg-row', type: 'button', onclick: () => go('storage', g.path ? { path: g.path } : {}), 'aria-label': `${g.label}, ${size(g.bytes)}. Open in Storage` },
        h('i', { style: { background: g.c }, 'aria-hidden': 'true' }),
        h('span', { class: 'dleg-text' }, h('b', { text: g.label }), h('span', { class: 'sub', text: g.hint })),
        h('span', { class: 'num', text: size(g.bytes) }),
        h('span', { class: 'num muted', text: `${pctOf(g.bytes).toFixed(0)}%` }))))) : null;
    const measuredAt = d.measured_at ? `Measured ${ago(d.measured_at)}` : '';
    const diskCard = h('div', { class: `card drive ${tone}` },
      ring(pct, `${drive} is ${pct.toFixed(0)}% used: ${size(d.used)} of ${size(d.total)}`, tone),
      h('div', { class: 'drive-main' },
        h('div', { class: 'drive-head' },
          h('div', {}, h('h2', { text: drive }), h('span', { class: 'pill', text: 'Local disk' })),
          h('div', { class: 'drive-free' }, h('b', { text: `${size(d.free)} free` }), ` of ${size(d.total)}`)),
        dbar,
        legend || h('div', { class: 'muted small', text: `${size(d.used)} used. Measure your folders to see what is using it.` }),
        h('div', { class: 'drive-foot' },
          h('button', { class: 'btn primary', type: 'button', onclick: () => go('storage', segs.length ? {} : { refresh: true }) },
            segs.length ? 'Explore storage' : 'See what\'s using space', h('span', { 'aria-hidden': 'true', html: ICON.send })),
          measuredAt ? h('span', { class: 'muted small', text: measuredAt }) : null)),
      slot);

    const confLine = (k, label) => h('div', { class: 'conf-line' },
      h('span', { class: `badge ${k}`, text: label }),
      h('span', { class: 'muted', text: plural(sg[k]?.count || 0, 'file') }),
      h('span', { class: 'num', text: size(sg[k]?.bytes || 0) }));

    const canCard = statCard('broom', 'Linis can clean', size(allBytes), 'Review files before cleaning',
      [h('div', { class: 'conf-lines' }, confLine('high', 'proven'), confLine('medium', 'likely'), confLine('low', 'maybe')), extraCleanLines(o)],
      h('button', { class: 'btn', type: 'button', onclick: () => go('clean') }, 'Review suggestions'));
    const tickCard = statCard('check', 'Ticked to clean', size(tk.bytes), `${plural(tk.count || 0, 'file')} selected`, null,
      tk.count ? h('button', { class: 'btn primary', type: 'button', onclick: () => cleanFlow() }, 'Clean selected')
        : h('button', { class: 'btn', type: 'button', onclick: () => go('clean') }, 'Choose files'));
    const binCard = statCard('bin', 'In Recycle Bin', size(bin.linis_bytes),
      bin.batches ? `${plural(bin.batches, 'batch', 'batches')} from Linis · space returns when emptied` : 'Nothing from Linis is waiting', null,
      h('button', { class: 'btn', type: 'button', onclick: () => go('bin') }, 'Open Recycle Bin'));

    const ls = o.last_scan;
    const bar = (glyph, label, value, button, more) => h('div', { class: 'card infobar' },
      h('span', { class: 'tile small', 'aria-hidden': 'true', html: ICON[glyph] }),
      h('div', { class: 'infobar-label', text: label }),
      h('div', { class: 'infobar-value' }, value),
      button, more);
    const scanBar = bar('clock', 'Last scan',
      ls ? h('span', { title: dateText(ls.when) }, h('b', { text: ago(ls.when) }), ` · ${Number(ls.files || 0).toLocaleString()} files checked`)
        : 'Linis hasn\'t scanned your folders yet.',
      h('button', { class: 'btn primary', type: 'button', 'data-scan-btn': '', onclick: runScan }, 'Scan now'),
      h('div', { class: 'scan-state', 'data-scan-state': '', 'aria-live': 'polite' }));
    const s = o.screens;
    const shotsBar = !s ? null : bar('shot', 'Screenshots',
      s.total ? [h('b', { text: `${Number(s.analyzed || 0).toLocaleString()} analyzed` }), ' · ',
        h('b', { text: `${Number(s.suggested || 0).toLocaleString()} suggested` }), ` (${size(s.suggested_bytes || 0)})`]
        : 'No screenshots in Pictures\\Screenshots yet. New ones show up by themselves.',
      h('button', { class: 'btn', type: 'button', onclick: () => go('screens') }, 'Open Screenshots'));

    const appsList = h('ul', { class: 'list' }, (o.top_apps || []).map(a => h('li', {},
      h('button', { class: 'list-row has-ico', type: 'button', onclick: () => go('apps', { open: a.name }), 'aria-label': `${a.name}, ${size(a.total)}. Open details` },
        iconTile(a.icon, appLetter(a.name)),
        h('span', { class: 'name', text: a.name }),
        h('span', { class: 'num', text: size(a.total) })))));
    const foldersList = h('ul', { class: 'list' }, (o.top_folders || []).map(f => {
      const name = String(f.path).replace(/[\\/]+$/, '').split(/[\\/]/).pop() || f.path;
      return h('li', {},
        h('button', { class: 'list-row has-ico', type: 'button', title: f.path, onclick: () => go('storage', { path: f.path }), 'aria-label': `${f.path}, ${size(f.size)}. Open folder` },
          iconTile(f.icon, { glyph: FOLDER_GLYPH[name.toLowerCase()] || 'folder' }),
          h('span', { style: { minWidth: 0 } }, h('span', { class: 'name', style: { display: 'block' }, text: name }),
            h('span', { class: 'sub', style: { display: 'block' }, text: f.hint || f.path })),
          h('span', { class: 'num', text: size(f.size) })));
    }));

    const listCard = (title, more, page, list, none) => h('div', { class: 'card' },
      h('div', { class: 'row' }, h('h2', { text: title }), h('button', { class: 'btn ghost small', type: 'button', onclick: () => go(page) }, more)),
      list || h('div', { class: 'empty', text: none }));

    clear(root,
      pageHead('h-overview', 'Overview', 'A clear view of your storage.',
        h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Refresh the overview', title: 'Refresh', html: ICON.refresh, onclick: () => loadOverview() })),
      diskCard,
      h('div', { class: 'stats' }, canCard, tickCard, binCard),
      scanBar,
      h('div', { class: 'grid cols-2', style: { marginTop: '16px' } },
        listCard('Biggest apps', 'All apps', 'apps', (o.top_apps || []).length ? appsList : null, 'Apps haven\'t been measured yet. Open the Apps page.'),
        listCard('Biggest folders', 'Storage', 'storage', (o.top_folders || []).length ? foldersList : null, 'No storage report yet. Open the Storage page.')),
      shotsBar,
      extrasSection());
    mascot.dock(slot);
    updateScanUI();
  }

  /** "+ X GB old temp files" / "+ X GB in developer caches": they go to the Clean page section. */
  function extraCleanLines(o) {
    const t = o.temp || {};
    const c = o.caches;
    const h0 = o.hidden;
    const known = !!t.from;
    return h('div', { class: 'extra-lines' },
      h('button', { class: 'link-btn extra-line', type: 'button', onclick: () => go('clean', { section: 'temp' }) },
        known
          ? [h('b', { text: `+ ${t.from === 'storage' ? '~' : ''}${size(t.old_bytes)}` }), ' old temp files']
          : [h('b', { text: '+ old temp files' }), h('span', { class: 'muted', text: ' · scan to see' })]),
      c && c.total ? h('button', { class: 'link-btn extra-line', type: 'button', onclick: () => go('clean', { section: 'caches' }) },
        h('b', { text: `+ ${size(c.total)}` }), ' in developer caches') : null,
      h0 && h0.total ? h('button', { class: 'link-btn extra-line', type: 'button', onclick: () => go('clean', { section: 'hidden' }) },
        h('b', { text: `+ ${size(h0.total)}` }), ' in big hidden files') : null);
  }

  // Setup check (optional AI parts) + Start with Windows. Loaded after the page so Ollama checks never slow it.
  function extrasSection() {
    const box = h('div', { class: 'grid cols-2 section', id: 'ov-extras' });
    loadExtras(box);
    return box;
  }

  async function loadExtras(box, recheck) {
    if (recheck) state.setup = null;
    const [st, sc] = await Promise.all([call('startup_status'), state.setup ? Promise.resolve(state.setup) : call('setup_check')]);
    if (sc) state.setup = sc;
    if (!box.isConnected) return;
    clear(box, startupCard(st), sc ? setupCard(sc, box) : null);
  }

  function startupCard(st) {
    const on = !!(st && st.enabled);
    const input = h('input', { type: 'checkbox', id: 'startup-switch', role: 'switch', 'aria-checked': String(on) });
    input.checked = on;
    input.onchange = async () => {
      input.disabled = true;
      const r = await call('startup_set', input.checked);
      input.disabled = false;
      if (!r) { input.checked = !input.checked; return; }
      input.checked = !!r.enabled;
      input.setAttribute('aria-checked', String(!!r.enabled));
      toast(r.enabled ? 'Linis will start with Windows and watch Downloads and Screenshots in the tray. It only tells you what can go.' : 'Linis won\'t start with Windows any more.', 'ok', 6500);
    };
    return h('div', { class: 'card' },
      h('div', { class: 'card-title', text: 'Settings' }),
      h('label', { class: 'switch-row', for: 'startup-switch' },
        h('span', {}, h('b', { text: 'Start with Windows' }),
          h('span', { class: 'sub', style: { display: 'block' }, text: 'A tray icon watches Downloads and Screenshots and tells you when something can go. It never deletes or ticks anything.' })),
        h('span', { class: 'switch' }, input, h('span', { class: 'knob', 'aria-hidden': 'true' }))),
      st && st.note ? h('div', { class: 'scan-state', text: st.note }) : null);
  }

  function setupCard(sc, box) {
    const items = sc.items || [];
    const missing = items.filter(i => !i.ok);
    return h('div', { class: 'card' },
      h('div', { class: 'row' },
        h('div', { class: 'card-title', style: { margin: 0 }, text: 'Setup' }),
        h('button', { class: 'btn ghost small', type: 'button', onclick: () => loadExtras(box, true) }, 'Check again')),
      missing.length
        ? h('ul', { class: 'setup-list' }, items.map(i => h('li', { class: i.ok ? 'ok' : 'miss' },
            h('span', { class: 'dot', 'aria-hidden': 'true' }),
            h('span', { style: { minWidth: 0 } },
              h('b', { text: i.name }), h('span', { class: 'muted', text: ' · ' + i.detail }),
              !i.ok && i.fix ? h('span', { class: 'sub', style: { display: 'block' } }, /^(ollama|pip) /.test(i.fix) ? h('code', { text: i.fix }) : i.fix) : null))))
        : h('div', { style: { marginTop: '10px' } }, h('b', { text: 'Everything is ready.' }), h('span', { class: 'muted', text: ' The local AI, the screenshot model and Windows text recognition were all found.' })),
      h('div', { class: 'scan-state', text: 'Cleaning never needs these. They power the assistant and the Screenshot Analyzer, on this laptop only.' }));
  }

  // ================================================================== STORAGE
  function sizeBar(n, max, estimated) {
    const w = max > 0 ? Math.max(1, (n / max) * 100) : 0;
    return h('div', { class: 'sizebar' },
      h('div', { class: 'bar', 'aria-hidden': 'true' }, h('span', { style: { width: w + '%' } })),
      h('span', { class: 'val', text: (estimated ? '~' : '') + size(n), title: estimated ? 'Estimated' : null }));
  }

  async function loadStorage(params = {}) {
    if (params.path) return openFolder(params.path);
    if (state.storage.folder && !params.report) return renderFolder(state.storage.folder);
    if (state.storage.report && !params.refresh) return renderReport(state.storage.report);
    const root = $('#page-storage');
    clear(root, pageHead('h-storage', 'Storage'),
      spinnerLine(params.refresh ? 'Measuring your folders… this can take a minute or two.' : 'Loading the storage report…'));
    state.storage.loading = true;
    const r = await call('storage_report', !!params.refresh);
    state.storage.loading = false;
    if (!r) {
      clear(root, pageHead('h-storage', 'Storage'), h('div', { class: 'empty', text: 'Couldn\'t load the storage report.' }));
      return;
    }
    state.storage.report = r;
    state.storage.folder = null;
    if (state.page === 'storage') renderReport(r);
  }

  /** Storage rows about the hibernation / page file, WSL or Docker disks link to the Big hidden files card. */
  const HIDDEN_HINT = /hiberfil|pagefile|\.vhdx|\bwsl\b|docker disk|docker\\wsl|big hidden files/i;

  function renderReport(r) {
    const root = $('#page-storage');
    const refreshBtn = h('button', { class: 'btn', type: 'button', onclick: () => loadStorage({ refresh: true, report: true }) }, h('span', { html: ICON.refresh, style: { display: 'inline-flex' } }), 'Measure again');
    const secs = r.sections || [];
    const measured = secs.reduce((a, s) => a + (s.total || 0), 0);

    // ---- where the space goes
    const d = (state.overview && state.overview.disk) || null;
    const parts = secs.map(s => ({ label: s.title, value: s.total || 0 }));
    const biggest = secs.slice().sort((a, b) => (b.total || 0) - (a.total || 0))[0];
    const top = h('div', { class: 'storage-top' },
      h('div', { class: 'card' },
        h('div', { class: 'row' }, h('h2', { text: 'Where your space goes' }),
          h('span', { class: 'muted small', text: r.created_at ? `Measured ${ago(r.created_at)}` : '' })),
        parts.length ? donut(parts, [size(measured), 'measured'], `Measured space: ${parts.map(p => `${p.label} ${size(p.value)}`).join(', ')}`)
          : h('div', { class: 'empty', text: 'Nothing measured yet.' })),
      h('div', { class: 'storage-side' },
        biggest ? statCard('folder', 'Biggest area', size(biggest.total), biggest.title, null) : null,
        d && d.total ? statCard('clock', 'Free space', size(d.free), `of ${size(d.total)} on Drive ${d.drive || 'C:'}`, null,
          h('button', { class: 'btn', type: 'button', onclick: () => go('clean') }, 'Free up space')) : null));

    // ---- biggest folders as tiles
    const seen = new Set();
    const rows = secs.flatMap(s => s.rows || []).filter(x => x.path && !/\.[a-z0-9]{2,4}$/i.test(x.path))
      .sort((a, b) => b.size - a.size).filter(x => !seen.has(x.path) && seen.add(x.path)).slice(0, 8);
    const maxRow = rows.length ? rows[0].size : 0;
    const tiles = rows.length ? h('section', { class: 'section', 'aria-labelledby': 'h-ftiles' },
      h('h2', { id: 'h-ftiles', text: 'Biggest folders' }),
      h('div', { class: 'ftiles' }, rows.map(x => h('button', {
        class: 'card ftile', type: 'button', title: x.path, onclick: () => openFolder(x.path), 'aria-label': `${baseName(x.path)}, ${size(x.size)}. Open folder`,
      },
        h('div', { class: 'ftile-top' }, iconTile(null, { glyph: FOLDER_GLYPH[baseName(x.path).toLowerCase()] || 'folder' }, { cls: '', kind: 'folder', key: x.path }),
          h('span', { class: 'big', text: (x.estimated ? '~' : '') + size(x.size) })),
        h('div', { class: 'ftile-name', text: baseName(x.path) }),
        h('div', { class: 'ftile-hint', text: x.hint || x.path }),
        meter(x.size, maxRow))))) : null;

    // ---- every section as a table
    const sections = secs.map(sec => {
      const list = sec.rows || [];
      const max = Math.max(0, ...list.map(x => x.size || 0));
      return h('section', { class: 'section' },
        h('div', { class: 'sec-head' }, h('h2', { text: sec.title }), sec.total ? h('span', { class: 'muted num', text: size(sec.total) }) : null),
        list.length ? h('div', { class: 'table-wrap' }, h('table', {},
          h('thead', {}, h('tr', {}, h('th', { text: 'Folder' }), h('th', { text: 'Size', style: { width: '220px' } }), h('th', { text: 'What it is' }))),
          h('tbody', {}, list.map(row => {
            const isFile = /\.[a-z0-9]{2,4}$/i.test(row.path || '');
            const tr = h('tr', { class: 'clickable' },
              h('td', { class: 'wrap name-col' }, h('button', { class: 'link-btn name-cell', type: 'button', title: row.path, onclick: (e) => { e.stopPropagation(); openFolder(row.path); } },
                isFile ? iconTile(null, { glyph: 'file' }) : iconTile(null, { glyph: 'folder' }, { kind: 'folder', key: row.path }),
                h('span', {}, h('span', { class: 'name', text: baseName(row.path) }), h('span', { class: 'sub path', text: row.path })))),
              h('td', {}, sizeBar(row.size, max, row.estimated)),
              h('td', { class: 'wrap muted' }, row.hint || '',
                /\\AppData\\Local\\Temp\\?$/i.test(row.path || '')
                  ? h('div', { style: { marginTop: '6px' } }, h('button', { class: 'btn small', type: 'button', onclick: (e) => { e.stopPropagation(); go('clean', { section: 'temp' }); } }, 'Clean old temp files'))
                  : HIDDEN_HINT.test(`${row.hint || ''} ${row.path || ''}`)
                    ? h('div', { style: { marginTop: '6px' } }, h('button', { class: 'btn small', type: 'button', onclick: (e) => { e.stopPropagation(); go('clean', { section: 'hidden' }); } }, 'Big hidden files'))
                    : null));
            tr.addEventListener('click', () => openFolder(row.path));
            return tr;
          }))))
          : h('div', { class: 'note', text: 'Nothing big here.' }));
    });
    clear(root,
      pageHead('h-storage', 'Storage', 'Read-only: looking never changes anything.', refreshBtn),
      secs.length ? [top, tiles, sections] : h('div', { class: 'empty', text: 'No folders measured yet. Press Measure again.' }));
    fillIcons(root);
  }

  async function openFolder(path) {
    const root = $('#page-storage');
    if (state.page !== 'storage') { go('storage', { path }); return; }
    clear(root, pageHead('h-storage', 'Storage'), spinnerLine('Looking inside ' + path + '…'));
    const r = await call('folder', path);
    if (!r) {
      if (state.storage.folder) renderFolder(state.storage.folder);
      else if (state.storage.report) renderReport(state.storage.report);
      else clear(root, pageHead('h-storage', 'Storage'), h('div', { class: 'empty', text: 'Couldn\'t open that folder.' }),
        h('div', { style: { textAlign: 'center' } }, h('button', { class: 'btn', type: 'button', onclick: () => loadStorage({ report: true }) }, 'Back to the storage report')));
      return;
    }
    state.storage.folder = r;
    if (state.page === 'storage') renderFolder(r);
  }

  function crumbs(path) {
    const nav = h('nav', { class: 'crumbs', 'aria-label': 'Folder path' });
    nav.appendChild(h('button', { type: 'button', onclick: () => { state.storage.folder = null; loadStorage({ report: true }); } }, 'Storage report'));
    const parts = String(path).split(/[\\/]+/).filter(Boolean);
    let acc = '';
    parts.forEach((p, i) => {
      acc = i === 0 ? (/^[A-Za-z]:$/.test(p) ? p + '\\' : (String(path).startsWith('\\\\') ? '\\\\' + p : p)) : (acc.endsWith('\\') ? acc + p : acc + '\\' + p);
      const target = acc;
      nav.appendChild(h('span', { class: 'sep', 'aria-hidden': 'true', text: '›' }));
      nav.appendChild(h('button', { type: 'button', 'aria-current': i === parts.length - 1 ? 'location' : false, onclick: () => openFolder(target) }, p));
    });
    return nav;
  }

  function canCleanCell(v) {
    if (v === true) return h('span', { class: 'ok', text: 'Yes' });
    if (v === false || v === null || v === undefined || v === '') return h('span', { class: 'muted', text: '—' });
    const s = String(v);
    const cls = /^yes/i.test(s) ? 'ok' : /^(maybe|some|partly|ask)/i.test(s) ? 'warn' : 'muted';
    return h('span', { class: cls, text: s });
  }

  function renderFolder(f) {
    const root = $('#page-storage');
    const items = f.items || [];
    const max = Math.max(0, ...items.map(i => i.size || 0));
    const head = h('div', { class: 'card folder-head' },
      iconTile(null, { glyph: 'folder' }, { cls: '', kind: 'folder', key: f.path }),
      h('div', { style: { minWidth: 0, flex: 1 } },
        h('div', { class: 'folder-title' }, h('h2', { text: baseName(f.path) }), h('span', { class: 'big', text: size(f.size) })),
        crumbs(f.path)),
      h('div', { class: 'toolbar' },
        h('button', { class: 'btn', type: 'button', disabled: !f.parent, onclick: () => f.parent && openFolder(f.parent), 'aria-label': 'Up one folder' },
          h('span', { html: ICON.up, style: { display: 'inline-flex' } }), 'Up'),
        h('button', { class: 'btn', type: 'button', onclick: () => call('open_target', f.path) }, h('span', { html: ICON.open, style: { display: 'inline-flex' } }), 'Open in Explorer')));
    const table = items.length ? h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {},
        h('th', { text: 'Name' }), h('th', { text: 'Size', style: { width: '200px' } }), h('th', { text: 'What\'s inside' }), h('th', { text: 'Can Linis clean it?' }))),
      h('tbody', {}, items.map(it => {
        const tr = h('tr', { class: it.is_dir ? 'clickable' : '' },
          h('td', { class: 'wrap name-col' }, it.is_dir
            ? h('button', { class: 'link-btn name-cell', type: 'button', onclick: (e) => { e.stopPropagation(); openFolder(it.path); }, 'aria-label': `Open folder ${it.name}` },
              iconTile(null, { glyph: 'folder' }, { kind: 'folder', key: it.path }), h('span', { class: 'name', text: it.name }))
            : h('span', { class: 'name-cell' }, iconTile(null, { glyph: fileGlyph(it.name) }), h('span', { class: 'name', text: it.name }))),
          h('td', {}, sizeBar(it.size, max, it.estimated)),
          h('td', { class: 'wrap muted', text: it.summary || '' }),
          h('td', { class: 'wrap' }, canCleanCell(it.can_clean)));
        if (it.is_dir) tr.addEventListener('click', () => openFolder(it.path));
        return tr;
      })))) : h('div', { class: 'empty', text: 'This folder is empty.' });
    clear(root,
      pageHead('h-storage', 'Storage', 'Read-only: looking never changes anything.'),
      head,
      f.summary ? h('p', { class: 'folder-summary', text: f.summary }) : null,
      table);
    fillIcons(root);
  }

  // ================================================================== APPS
  const APP_SORTS = [
    { key: 'total', label: 'Size', dir: -1 },
    { key: 'name', label: 'Name', dir: 1 },
    { key: 'last_active', label: 'Last used', dir: -1 },
    { key: 'data', label: 'Cache / data', dir: -1 },
  ];

  async function loadApps(params = {}) {
    const root = $('#page-apps');
    if (!state.apps.data || params.refresh) {
      clear(root, pageHead('h-apps', 'Apps'), spinnerLine(params.refresh ? 'Measuring every app… this can take a minute.' : 'Loading your apps…'));
      const r = await call('apps_list', !!params.refresh);
      if (!r) {
        clear(root, pageHead('h-apps', 'Apps'), h('div', { class: 'empty', text: 'Couldn\'t load the app list.' }),
          h('div', { style: { textAlign: 'center' } }, h('button', { class: 'btn', type: 'button', onclick: () => loadApps({ refresh: false }) }, 'Try again')));
        return;
      }
      state.apps.data = r;
    } else if (params.keepDrawer) {
      const r = await callRaw('apps_list', false);
      if (r && !r.error) state.apps.data = r;
    }
    if (state.page !== 'apps') return;
    renderApps();
    if (params.open) openAppDetail(params.open);
    else if (params.keepDrawer && state.apps.selected && drawer.isOpen()) openAppDetail(state.apps.selected);
  }

  function renderApps() {
    const root = $('#page-apps');
    const d = state.apps.data;
    const all = d.apps || [];
    const search = h('input', {
      type: 'search', class: 'search', placeholder: 'Search apps', value: state.apps.q, 'aria-label': 'Search apps',
    });
    const list = h('div', { class: 'app-list', role: 'list' });
    const pills = h('div', { class: 'sort-pills', role: 'group', 'aria-label': 'Sort apps by' });
    const count = h('span', { class: 'muted small', 'aria-live': 'polite' });
    search.addEventListener('input', () => { state.apps.q = search.value; fill(); });
    const maxTotal = Math.max(0, ...all.map(a => a.total || 0));

    function fill() {
      const q = state.apps.q.trim().toLowerCase();
      let shown = all.filter(a => !q || `${a.name} ${a.publisher || ''} ${a.hint || ''}`.toLowerCase().includes(q));
      const k = state.apps.sort, dir = state.apps.dir;
      shown = shown.slice().sort((a, b) => {
        let x = a[k], y = b[k];
        if (k === 'name' || k === 'hint') { x = String(x || '').toLowerCase(); y = String(y || '').toLowerCase(); return x < y ? -dir : x > y ? dir : 0; }
        return ((Number(x) || 0) - (Number(y) || 0)) * dir;
      });
      clear(pills, APP_SORTS.map(s => {
        const on = state.apps.sort === s.key;
        return h('button', {
          class: 'sort-pill' + (on ? ' on' : ''), type: 'button', 'aria-pressed': on ? 'true' : 'false',
          title: on ? 'Press again to reverse' : null,
          onclick: () => {
            if (state.apps.sort === s.key) state.apps.dir = -state.apps.dir;
            else { state.apps.sort = s.key; state.apps.dir = s.dir; }
            fill();
          },
        }, s.label, on ? h('span', { class: 'pill-dir', 'aria-hidden': 'true', text: state.apps.dir > 0 ? '↑' : '↓' }) : null);
      }));
      clear(list, shown.length ? shown.map(a => {
        const prog = a.program || 0, data = a.data || 0, tot = a.total || prog + data;
        const row = h('button', {
          class: 'card app-row' + (state.apps.selected === a.name ? ' selected' : ''), type: 'button', role: 'listitem',
          'data-name': a.name, onclick: () => openAppDetail(a.name),
          'aria-label': `${a.name}, ${size(tot)}${a.protected ? ', protected' : ''}. Show details`,
        },
          iconTile(null, appLetter(a.name), { cls: '', kind: 'app', key: a.name }),
          h('span', { class: 'app-main' },
            h('span', { class: 'app-name' }, h('span', { class: 'name', text: a.name }),
              a.protected ? h('span', { class: 'badge lock', title: a.protected }, h('span', { html: ICON.lock, style: { display: 'inline-flex' } }), 'protected') : null),
            h('span', { class: 'sub', text: [a.publisher, a.version].filter(Boolean).join(' · ') || ' ' })),
          h('span', { class: 'app-size' },
            h('span', { class: 'split', title: `Program ${size(prog)} · Cache / data ${size(data)}` },
              h('span', { class: 'split-a', style: { width: `${maxTotal ? (prog / maxTotal) * 100 : 0}%` } }),
              h('span', { class: 'split-b', style: { width: `${maxTotal ? (data / maxTotal) * 100 : 0}%` } })),
            h('span', { class: 'num app-total', text: size(tot) })),
          h('span', { class: 'app-when' }, h('span', { class: 'sub', text: 'Last used' }),
            h('span', { text: a.last_active ? ago(a.last_active) : '—', title: dateText(a.last_active) || null })));
        return row;
      }) : h('div', { class: 'empty', text: q ? 'No app matches your search.' : 'No apps found.' }));
      count.textContent = q ? `${shown.length} of ${all.length} apps` : `${all.length} apps`;
      fillIcons(list);
    }

    const biggest = all.slice().sort((a, b) => (b.total || 0) - (a.total || 0))[0];
    const dataTotal = all.reduce((s, a) => s + (a.data || 0), 0);
    const stats = h('div', { class: 'stats' },
      statCard('grid', 'Apps installed', String(all.length), `${all.filter(a => a.protected).length} protected · Linis never removes these`, null),
      statCard('folder', 'Total size', size(d.total), `${size(dataTotal)} of it is cache and app data`, null),
      biggest ? (() => {
        const c = statCard('grid', 'Biggest app', size(biggest.total), biggest.name, null,
          h('button', { class: 'btn', type: 'button', onclick: () => openAppDetail(biggest.name) }, 'Details'));
        const tile = $('.tile', c);
        if (tile) tile.replaceWith(iconTile(null, appLetter(biggest.name), { cls: '', kind: 'app', key: biggest.name }));
        return c;
      })() : null);

    clear(root,
      pageHead('h-apps', 'Apps', d.measured_at ? `Measured ${ago(d.measured_at)}` : 'What each app takes up',
        h('button', { class: 'btn', type: 'button', onclick: () => loadApps({ refresh: true }) }, h('span', { html: ICON.refresh, style: { display: 'inline-flex' } }), 'Measure again')),
      stats,
      h('div', { class: 'toolbar apps-tools' }, search, pills, h('span', { class: 'split-key muted small' },
        h('i', { class: 'split-a' }), 'Program', h('i', { class: 'split-b' }), 'Cache / data'), count),
      list);
    fillIcons(stats);
    fill();
  }

  const drawer = (() => {
    const el = () => $('#app-drawer');
    const back = () => $('#drawer-backdrop');
    let returnFocus = null;
    return {
      isOpen: () => el().classList.contains('open'),
      open() {
        if (!this.isOpen()) returnFocus = document.activeElement;
        el().classList.add('open'); back().classList.add('open');
      },
      close() {
        if (!el().classList.contains('open')) return;
        el().classList.remove('open'); back().classList.remove('open');
        state.apps.selected = null;
        $$('#page-apps .app-row.selected').forEach(r => r.classList.remove('selected'));
        if (returnFocus && document.contains(returnFocus)) returnFocus.focus();
      },
    };
  })();

  async function openAppDetail(name) {
    state.apps.selected = name;
    $$('#page-apps .app-row').forEach(r => r.classList.toggle('selected', r.dataset.name === name));
    const el = $('#app-drawer');
    const closeBtn = h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Close details', html: ICON.close, onclick: () => drawer.close() });
    clear(el, h('div', { class: 'drawer-head' }, h('h2', { id: 'drawer-title', text: name }), closeBtn),
      h('div', { class: 'drawer-body' }, spinnerLine('Working out what belongs to this app…')));
    drawer.open();
    closeBtn.focus();
    const p = await call('app_plan', name);
    if (state.apps.selected !== name) return;
    if (!p) {
      clear($('.drawer-body', el), h('div', { class: 'note red', text: 'Couldn\'t load this app\'s details.' }));
      return;
    }
    renderAppDetail(p);
  }

  function renderAppDetail(p) {
    const el = $('#app-drawer');
    const workBytes = sum(p.work);
    const closeBtn = h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Close details', html: ICON.close, onclick: () => drawer.close() });
    const body = h('div', { class: 'drawer-body' },
      h('div', { class: 'drawer-chart' }, donut([
        { label: 'Program', value: p.program || 0 },
        { label: 'Cache Linis can clear', value: p.cache_total || 0 },
        { label: 'Other app data', value: Math.max(0, (p.data || 0) - (p.cache_total || 0)) },
      ], [size(p.total), 'in all'], `${p.name}: program ${size(p.program)}, cache and data ${size(p.data)}`)),
      p.hard_block ? h('div', { class: 'note red', style: { marginBottom: '14px' } }, h('strong', { text: 'Never removed. ' }), String(p.hard_block).replace(/^./, c => c.toUpperCase()) + '.')
        : p.dev_tool ? h('div', { class: 'note amber', style: { marginBottom: '14px' } }, h('strong', { text: 'Programming tool. ' }), 'Your code projects may use it. Linis removes it only after you type its exact name.')
          : p.protected ? h('div', { class: 'note amber', style: { marginBottom: '14px' } }, h('strong', { text: 'Protected. ' }), String(p.protected).replace(/^./, c => c.toUpperCase())) : null,
      h('dl', { class: 'kv' },
        h('dt', { text: 'Total' }), h('dd', {}, h('b', { text: size(p.total) })),
        h('dt', { text: 'Program' }), h('dd', { text: size(p.program) }),
        h('dt', { text: 'Cache / data' }), h('dd', { text: size(p.data) }),
        h('dt', { text: 'Cache Linis can clear' }), h('dd', { text: size(p.cache_total) }),
        p.install_location ? [h('dt', { text: 'Installed in' }), h('dd', { class: 'path', text: p.install_location })] : null,
        p.hint ? [h('dt', { text: 'Notes' }), h('dd', { class: 'muted', text: p.hint })] : null),
      (p.running || []).length ? h('div', { class: 'note amber', style: { marginBottom: '12px' } },
        h('strong', { text: 'Running now: ' }), p.running.join(', '), '. Close it before clearing its cache or removing leftovers.') : null,
      (p.work || []).length ? [
        h('div', { class: 'sub-h warn', text: `Your own work inside (${size(workBytes)})` }),
        h('p', { class: 'small warn', text: 'These look like files you made. "Remove app but keep your work" leaves them alone.' }),
        pathList(p.work, { cls: 'amber' })] : null,
      h('div', { class: 'sub-h', text: 'Where it lives' }),
      (p.targets || []).some(t => t.ok) ? pathList(p.targets.filter(t => t.ok))
        : h('p', { class: 'muted small', text: 'No folders found.' }),
      (p.targets || []).some(t => !t.ok) ? [
        h('div', { class: 'sub-h', text: 'Linis will not touch' }),
        pathList(p.targets.filter(t => !t.ok), { reasonKey: 'reason' })] : null,
      (p.cache || []).length ? [
        h('div', { class: 'sub-h', text: `Cache (${size(p.cache_total)})` }),
        pathList(p.cache.filter(c => c.ok)),
        p.cache.some(c => !c.ok) ? pathList(p.cache.filter(c => !c.ok), { reasonKey: 'reason' }) : null] : null);

    const removable = canRemove(p);
    const forceOnly = !removable && !p.has_uninstaller && p.can_force && !p.dev_tool;
    const cacheOk = p.cache_total > 0 && !p.dev_tool && !p.hard_block;
    const removeWhy = removable ? null : (p.hard_block || p.protected || p.hint || 'Linis can\'t uninstall this app.');
    const foot = h('div', { class: 'drawer-foot' },
      h('button', { class: 'btn danger', type: 'button', disabled: !removable, onclick: () => openRemovalWizard(p.name),
        'aria-describedby': removeWhy ? 'remove-why' : null }, 'Remove app…'),
      forceOnly ? h('button', { class: 'btn', type: 'button', onclick: () => openRemovalWizard(p.name, 'force') }, 'Force remove…') : null,
      h('button', { class: 'btn', type: 'button', disabled: !cacheOk, onclick: () => openRemovalWizard(p.name, 'cache') }, 'Clear cache…'),
      removeWhy ? h('div', { class: 'disabled-why', id: 'remove-why', text: 'Can\'t remove: ' + removeWhy + (forceOnly ? '. Force remove moves its files to the Recycle Bin instead.' : '') }) : null,
      removable && p.dev_tool ? h('div', { class: 'disabled-why warn', text: 'Programming tool: you\'ll type its exact name before its uninstaller starts.' }) : null,
      !cacheOk ? h('div', { class: 'disabled-why', text: p.cache_total > 0 ? 'Linis won\'t clear a protected app\'s cache.' : 'No cache to clear.' }) : null);
    const head = h('div', { class: 'drawer-head' },
      h('div', { class: 'drawer-title' }, iconTile(null, appLetter(p.name), { cls: '', kind: 'app', key: p.name }),
        h('div', {}, h('h2', { id: 'drawer-title', text: p.name }),
          p.publisher || p.version ? h('div', { class: 'sub', text: [p.publisher, p.version].filter(Boolean).join(' · ') }) : null)),
      closeBtn);
    clear(el, head, body, foot);
    fillIcons(head);
  }

  // ================================================================== REMOVAL WIZARD
  /**
   * Step by step; never skips a step.
   *   1 Choose → 2 Uninstall (not for cache) → 3 Leftovers preview → 4 Recycle Bin → 5 Done
   */
  /** auto (from the Assistant, after the user said yes in the chat): {mode, typed, onEnd(outcome)}. */
  async function openRemovalWizard(name, preMode, auto = null) {
    const m = openModal({ title: preMode === 'force' ? `Force remove ${name}` : `Remove ${name}`, wide: true });
    let changed = false;
    let forced = false;          // the Force remove path (never the first choice)
    let devTyped = '';           // programming tools: the exact name the user typed
    const out = { gone: false, moved: 0, notStarted: false };
    m.onClose = () => {
      if (changed) afterChange();
      if (auto && auto.onEnd) auto.onEnd({ changed, gone: out.gone, moved: out.moved, notStarted: out.notStarted, cache: !forced && mode === 'cache', forced });
    };
    m.set(spinnerLine('Loading…'));
    m.buttons([{ label: 'Cancel', onClick: () => m.close() }]);
    m.setBusy(true);
    const plan = await call('app_plan', name);
    m.setBusy(false);
    if (!plan) { m.close(); return; }
    const app = plan.name || name;
    m.setTitle(preMode === 'cache' ? `Clear ${app}'s cache` : preMode === 'force' ? `Force remove ${app}` : `Remove ${app}`);
    const workBytes = sum(plan.work);
    const hasWork = (plan.work || []).length > 0;
    const removable = canRemove(plan);
    const cacheOk = plan.cache_total > 0 && !plan.dev_tool && !plan.hard_block;
    let mode = preMode === 'cache' ? 'cache' : (removable ? 'all' : (cacheOk ? 'cache' : null));

    const STEPS = () => [
      { label: 'Choose', skip: preMode === 'force' },
      { label: 'Uninstall', skip: mode === 'cache' || preMode === 'force' },
      { label: forced ? 'Force remove' : 'Leftovers' },
      { label: 'Recycle Bin' },
      { label: 'Done' },
    ];
    const at = i => m.steps(STEPS(), i);

    // ---- step 1: choose
    function step1() {
      at(0);
      const opts = [];
      let cont = null;
      const opt = (value, title, amount, desc, { disabled = false, warn = null } = {}) => {
        const input = h('input', { type: 'radio', name: 'rm-mode', value, checked: mode === value, disabled });
        input.addEventListener('change', () => { mode = value; if (cont) cont.disabled = !mode; at(0); });
        const lab = h('label', { class: disabled ? 'disabled' : '' }, input,
          h('span', { class: 't' }, title, amount != null ? h('span', { class: 'num', text: size(amount) }) : null),
          desc ? h('span', { class: 'd', text: desc }) : null,
          warn ? h('span', { class: 'd warn', text: warn }) : null);
        opts.push(lab);
      };
      const workText = hasWork ? (plan.work.length === 1 ? size(workBytes) : `${plan.work.length} items, ${size(workBytes)}`) : '';
      opt('all', 'Remove the app and ALL its data', plan.total,
        removable ? 'Runs the app\'s own uninstaller, then moves what it leaves behind to the Recycle Bin.' : ('Not possible: ' + (plan.hard_block || plan.protected || plan.hint || 'Linis can\'t uninstall this app.')),
        { disabled: !removable, warn: hasWork && removable ? `Including your work: ${workText}` : null });
      if (hasWork) {
        opt('keep_work', 'Remove the app but KEEP your work', Math.max(0, (plan.total || 0) - workBytes),
          `Your own files (${size(workBytes)}) stay exactly where they are.`, { disabled: !removable });
      }
      opt('cache', 'Only clear its cache', plan.cache_total,
        !cacheOk && plan.cache_total > 0 ? 'Not possible: Linis won\'t clear a protected app\'s cache.'
          : plan.cache_total > 0 ? 'The app stays installed. It rebuilds its cache as needed.' : 'There is no cache to clear.',
        { disabled: !cacheOk });
      if (mode && opts.every(l => l.classList.contains('disabled') || $('input', l).value !== mode)) mode = null;

      m.set(
        h('fieldset', { style: { border: 0, padding: 0, margin: 0 } },
          h('legend', { class: 'sr-only', text: 'What should Linis do?' }),
          h('p', { text: 'What should Linis do?' }),
          h('div', { class: 'choice' }, opts)),
        (plan.running || []).length ? h('div', { class: 'note amber' }, h('strong', { text: 'Running now: ' }), plan.running.join(', '), '. Close it first.') : null,
        plan.dev_tool && removable ? h('div', { class: 'note amber' }, h('strong', { text: 'Programming tool. ' }), 'Your code projects may use it. You\'ll type its exact name before its uninstaller starts.') : null,
        h('div', { class: 'note' }, 'Uninstalling can\'t be undone with Undo. Leftovers go to the Recycle Bin first.'));
      [, cont] = m.buttons([
        { label: 'Cancel', onClick: () => m.close() },
        { label: 'Continue', kind: 'primary', disabled: !mode, onClick: () => { if (mode === 'cache') step3(); else step2(); } },
      ]);
    }

    // ---- step 2: uninstall
    function step2() {
      at(1);
      let startBtn;
      const tn = plan.dev_tool ? typedName(app, ok => { startBtn.disabled = !ok; }) : null;
      m.set(
        h('p', {}, 'Windows will open ', h('b', { text: app }), '\'s own uninstaller — click through it.'),
        h('p', { class: 'muted', text: 'Linis waits until Windows no longer lists the app (up to 5 minutes). Only then does it look at the leftovers.' }),
        hasWork && mode === 'keep_work' ? h('div', { class: 'note green', text: `Your work (${size(workBytes)}) will be kept.` }) : null,
        tn ? h('div', { class: 'note red', style: { marginTop: '12px' } },
          h('strong', { text: `${app} may be used by your code projects; they can stop working.` }), tn.wrap) : null,
        h('div', { class: 'note' }, 'Uninstalling can\'t be undone with Undo.'));
      [, , startBtn] = m.buttons([
        { label: 'Back', left: true, onClick: () => step1() },
        { label: 'Cancel', onClick: () => m.close() },
        { label: 'Start uninstaller', kind: tn ? 'danger' : 'primary', disabled: !!tn, onClick: () => { if (tn && !tn.ok()) return; devTyped = tn ? tn.value() : ''; startUninstall(); } },
      ]);
    }

    async function startUninstall() {
      m.set(h('div', { class: 'wait', role: 'status' },
        h('span', { class: 'spinner big', 'aria-hidden': 'true' }),
        h('div', {}, h('b', { text: 'Waiting for the uninstaller… (up to 5 minutes)' })),
        h('div', { class: 'muted', text: `Click through ${app}'s uninstaller window. It may be behind this one.` })));
      m.buttons([]);
      m.setBusy(true);
      const r = await call('app_uninstall', app, devTyped);
      m.setBusy(false);
      changed = true;
      if (!r) {
        out.notStarted = true;
        stopped('The uninstaller didn\'t run.', 'Nothing was deleted.');
        return;
      }
      if (r.gone) {
        out.gone = true;
        if (auto) { step3(); return; }   // the user already said yes in the chat
        at(1);
        m.set(h('div', { class: 'note green' }, h('strong', { text: `${app} is uninstalled. ` }), r.message || ''),
          h('p', { style: { marginTop: '12px' }, text: 'Next, Linis shows you what it left behind before anything is moved.' }));
        m.buttons([
          { label: 'Cancel', onClick: () => m.close() },
          { label: 'Continue', kind: 'primary', onClick: () => step3() },
        ]);
        return;
      }
      if (!r.started) {
        out.notStarted = true;
        stopped(r.message || 'The uninstaller didn\'t start.', 'Nothing was deleted.', { force: true });
        return;
      }
      stillInstalled(r.message);
    }

    function stillInstalled(message) {
      at(1);
      m.set(h('h3', { class: 'warn', text: 'Still installed', style: { marginBottom: '8px' } }),
        message ? h('p', { text: message }) : null,
        h('p', { class: 'muted', text: 'If the uninstaller is still open, finish it first. If you cancelled it, that\'s fine — nothing else was deleted.' }));
      m.buttons([
        { label: 'Cancel', onClick: () => m.close() },
        forceButton(),
        {
          label: 'I closed the uninstaller — check again', kind: 'primary', onClick: async () => {
            m.setBusy(true);
            m.set(spinnerLine('Checking…'));
            const r = await call('app_is_installed', app);
            m.setBusy(false);
            if (!r) { stillInstalled(message); return; }
            if (r.installed) stopped(`${app} is still installed, so Linis stopped here.`, 'Nothing else was deleted.', { force: true });
            else { out.gone = true; step3(); }
          },
        },
      ].filter(Boolean));
    }

    /** Secondary "Force remove…" button: only after the official uninstaller failed, and never for Windows parts. */
    function forceButton() {
      return plan.can_force ? { label: 'Force remove…', onClick: () => forceStep() } : null;
    }

    function stopped(title, line, { force = false } = {}) {
      m.steps(null);
      const f = force ? forceButton() : null;
      m.set(h('div', { class: 'note amber' }, h('strong', { text: title + ' ' }), line),
        f ? h('p', { class: 'muted', style: { marginTop: '12px' }, text: `Force remove moves ${app}'s program folder, data and shortcuts to the Recycle Bin without its uninstaller. You see everything first.` }) : null);
      m.buttons([f, { label: 'Close', kind: 'primary', onClick: () => m.close() }].filter(Boolean));
    }

    // ---- force remove (only after the uninstaller failed / didn't start / app still listed)
    async function forceStep() {
      forced = true;
      at(2);
      m.set(spinnerLine('Working out what Force remove would move…'));
      m.buttons([]);
      m.setBusy(true);
      const fp = await call('force_plan', app);
      m.setBusy(false);
      if (!fp) { stopped('Couldn\'t prepare Force remove.', 'Nothing was changed.'); return; }
      if (fp.blocked || fp.hard_block) {
        m.steps(null);
        m.set(h('div', { class: 'note red' }, h('strong', { text: `Linis won't remove ${app}, not even by force. ` }), String(fp.blocked || fp.hard_block)));
        m.buttons([{ label: 'Close', kind: 'primary', onClick: () => m.close() }]);
        return;
      }
      if ((fp.running || []).length) {
        m.set(h('div', { class: 'note amber' }, h('strong', { text: `${app} is running. ` }), 'Close these programs, then Check again:'),
          h('ul', { class: 'plist' }, fp.running.map(e => h('li', {}, h('span', { class: 'path', text: e }), h('span')))),
          h('p', { class: 'muted', style: { marginTop: '10px' }, text: 'Nothing was changed.' }));
        m.buttons([
          { label: 'Cancel', onClick: () => m.close() },
          { label: 'Check again', kind: 'primary', onClick: () => forceStep() },
        ]);
        return;
      }
      const items = (fp.items || []).filter(i => i.ok), kept = (fp.items || []).filter(i => !i.ok);
      if (!items.length && !fp.registry_key) {
        m.set(h('div', { class: 'note green' }, h('strong', { text: 'Nothing left to remove. ' }), `Linis found nothing of ${app} it may move.`),
          kept.length ? [h('div', { class: 'sub-h', text: 'Kept' }), pathList(kept, { showSize: false, reasonKey: 'reason' })] : null);
        m.buttons([{ label: 'Done', kind: 'primary', onClick: () => m.close() }]);
        return;
      }
      const tooBig = fp.too_big || [];
      const tooBigSet = new Set(tooBig.map(t => t.path));
      const group = (kind, title) => {
        const list = items.filter(i => i.kind === kind && !tooBigSet.has(i.path));
        return list.length ? [h('div', { class: 'sub-h', text: `${title} — ${size(sum(list))}` }), h('div', { class: 'scroll' }, pathList(list))] : null;
      };
      const needName = !!(fp.typed_name_required || fp.dev_tool);
      let nameOk = !needName, delOk = false, goBtn;
      const update = () => { goBtn.disabled = !nameOk; };
      const tn = needName ? typedName(fp.name || app, ok => { nameOk = ok; update(); }) : null;
      const td = tooBig.length ? typedDelete(v => { delOk = v; }, 'Type delete to include them (otherwise they are skipped)') : null;
      const binBytes = sum(items.filter(i => !tooBigSet.has(i.path)));
      m.set(
        h('p', {}, 'Force remove skips ', h('b', { text: app }), '\'s own uninstaller. This is what Linis will move to the Recycle Bin. Nothing has been moved yet.'),
        group('program', 'Program folder'),
        group('data', 'Data folders'),
        group('shortcut', 'Shortcuts'),
        fp.registry_key ? [h('div', { class: 'sub-h', text: 'Registry' }),
          h('p', { class: 'small', text: 'Windows\' uninstall entry (a backup is saved so Undo can restore it).' })] : null,
        h('div', { class: 'total-line' }, h('span', { text: 'Total to the Recycle Bin' }), h('span', { text: size(binBytes) })),
        (fp.work || []).length ? h('div', { class: 'note green', style: { marginTop: '12px' } },
          h('strong', { text: `Your projects stay (${size(sum(fp.work))}): ` }), fp.work.map(w => w.path).join(', ')) : null,
        kept.length ? [h('div', { class: 'sub-h', text: 'Kept (Linis won\'t touch these)' }), h('div', { class: 'scroll' }, pathList(kept, { showSize: false, reasonKey: 'reason' }))] : null,
        fp.needs_admin ? h('div', { class: 'note amber', style: { marginTop: '12px' } }, h('strong', { text: 'Windows will ask for admin permission. ' }), `${app} is installed for all users (in Program Files).`) : null,
        tooBig.length ? h('div', { class: 'note red', style: { marginTop: '12px' } },
          h('strong', { text: `Too big for the Recycle Bin — this part would be deleted permanently (${size(sum(tooBig))})` }),
          h('div', { class: 'scroll', style: { margin: '8px 0' } }, pathList(tooBig, { cls: 'red' })),
          h('div', { text: 'This can\'t be undone. Leave the box empty to skip these.' }),
          td.wrap) : null,
        tn ? h('div', { class: 'note red', style: { marginTop: '12px' } },
          h('strong', { text: `${app} may be used by your code projects; they can stop working.` }), tn.wrap) : null,
        h('p', { class: 'muted small', style: { marginTop: '12px' }, text: 'Linis checks everything again just before moving.' }));
      [, goBtn] = m.buttons([
        { label: 'Cancel', onClick: () => m.close() },
        { label: 'Force remove', kind: 'danger', disabled: !nameOk, onClick: () => { if (!nameOk) return; doForce(tn ? tn.value() : '', delOk ? 'delete' : ''); } },
      ]);
    }

    async function doForce(typed, confirmWord) {
      at(3);
      m.set(h('div', { class: 'wait', role: 'status' }, h('span', { class: 'spinner big', 'aria-hidden': 'true' }),
        h('b', { text: 'Force removing…' }),
        h('div', { class: 'muted', text: 'If Windows asks for admin permission, answer it (the prompt may be behind this window).' })));
      m.buttons([]);
      m.setBusy(true);
      const res = await call('force_remove', app, typed, confirmWord);
      m.setBusy(false);
      if (!res) {
        m.set(h('div', { class: 'note amber' }, h('strong', { text: 'Nothing was moved. ' }), 'See the message in the corner.'));
        m.buttons([{ label: 'Close', onClick: () => m.close() }, { label: 'Look again', kind: 'primary', onClick: () => forceStep() }]);
        return;
      }
      if (res.cancelled) {
        m.set(h('div', { class: 'note amber' }, h('strong', { text: 'You declined the admin prompt. ' }), 'Nothing was changed.'));
        m.buttons([{ label: 'Close', onClick: () => m.close() }, { label: 'Try again', kind: 'primary', onClick: () => forceStep() }]);
        return;
      }
      changed = true;
      out.gone = true;
      step4(res);
    }

    // ---- step 3: leftovers preview
    async function step3() {
      at(2);
      m.set(spinnerLine(mode === 'cache' ? 'Finding the cache…' : 'Finding what was left behind…'));
      m.buttons([]);
      m.setBusy(true);
      const lo = await call('leftovers', app, mode);
      m.setBusy(false);
      if (!lo) {
        m.set(h('div', { class: 'note amber' }, h('strong', { text: 'Couldn\'t preview the leftovers. ' }), 'Nothing was deleted.'));
        m.buttons([
          { label: 'Close', onClick: () => m.close() },
          { label: 'Try again', kind: 'primary', onClick: () => step3() },
        ]);
        return;
      }
      const items = lo.items || [], tooBig = lo.too_big || [], kept = lo.kept || [];
      if ((lo.running || []).length) {
        m.set(h('div', { class: 'note amber' }, h('strong', { text: 'Close these programs first: ' }), lo.running.join(', ')),
          h('p', { class: 'muted', style: { marginTop: '10px' }, text: 'Linis never moves files a running program is using. Nothing was moved.' }));
        m.buttons([
          { label: 'Cancel', onClick: () => m.close() },
          { label: 'Check again', kind: 'primary', onClick: () => step3() },
        ]);
        return;
      }
      if (!items.length) {
        m.set(h('div', { class: 'note green' }, h('strong', { text: 'Nothing left behind. ' }), mode === 'cache' ? 'There is no cache to clear right now.' : `${app} left nothing Linis can find.`),
          kept.length ? [h('div', { class: 'sub-h', text: 'Kept' }), pathList(kept, { showSize: false, reasonKey: 'reason' })] : null);
        m.buttons([{ label: 'Done', kind: 'primary', onClick: () => summary(null, null) }]);
        return;
      }
      const tooBigSet = new Set(tooBig.map(t => t.path));
      const binItems = items.filter(i => !tooBigSet.has(i.path));
      const binBytes = sum(binItems), tooBigBytes = sum(tooBig);
      let typedOk = false;
      let moveBtn;
      const moveLabel = () => {
        const n = binItems.length + (typedOk ? tooBig.length : 0);
        return binItems.length ? `Move ${plural(binItems.length, 'item')} (${size(binBytes)}) to the Recycle Bin` + (typedOk && tooBig.length ? ` + delete ${tooBig.length}` : '')
          : (typedOk ? `Delete ${plural(n, 'item')} permanently` : 'Move to Recycle Bin');
      };
      const td = tooBig.length ? typedDelete(v => {
        typedOk = v;
        moveBtn.textContent = moveLabel();
        moveBtn.disabled = !(binItems.length || typedOk);
        moveBtn.className = 'btn ' + (typedOk ? 'danger' : 'primary');
      }, 'Type delete to include them (otherwise they are skipped)') : null;

      m.set(
        h('p', {}, mode === 'cache' ? 'This is the cache Linis found. ' : `This is what ${app} left behind. `, 'Nothing has been moved yet.'),
        binItems.length ? [h('div', { class: 'sub-h', text: `To the Recycle Bin — ${plural(binItems.length, 'item')}` }), h('div', { class: 'scroll' }, pathList(binItems))] : null,
        binItems.length ? h('div', { class: 'total-line' }, h('span', { text: 'Total to the Recycle Bin' }), h('span', { text: size(binBytes) })) : null,
        kept.length ? [h('div', { class: 'sub-h', text: 'Kept (Linis won\'t touch these)' }), h('div', { class: 'scroll' }, pathList(kept, { showSize: false, reasonKey: 'reason' }))] : null,
        lo.evict_bytes > 0 ? h('div', { class: 'note amber', style: { marginTop: '12px' } },
          h('strong', { text: 'Your Recycle Bin is nearly full. ' }),
          `To make room, Windows may permanently remove about ${size(lo.evict_bytes)} of the oldest things already in it.`) : null,
        lo.bin_off ? h('div', { class: 'note red', style: { marginTop: '12px' } },
          h('strong', { text: 'The Recycle Bin is turned off for this drive. ' }), 'Anything removed here would be deleted permanently.') : null,
        tooBig.length ? h('div', { class: 'note red', style: { marginTop: '12px' } },
          h('strong', { text: `Too big for the Recycle Bin — this part would be deleted permanently (${size(tooBigBytes)})` }),
          h('div', { class: 'scroll', style: { margin: '8px 0' } }, pathList(tooBig, { cls: 'red' })),
          h('div', { text: 'This can\'t be undone. Leave the box empty to skip these.' }),
          td.wrap) : null,
        h('p', { class: 'muted small', style: { marginTop: '12px' }, text: 'Linis checks everything again just before moving.' }));
      [, moveBtn] = m.buttons([
        { label: 'Cancel', onClick: () => m.close() },
        { label: moveLabel(), kind: 'primary', disabled: !binItems.length, onClick: () => doMove(typedOk ? 'delete' : '') },
      ]);
    }

    async function doMove(confirmWord) {
      at(3);
      m.set(h('div', { class: 'wait', role: 'status' }, h('span', { class: 'spinner big', 'aria-hidden': 'true' }),
        h('b', { text: 'Moving to the Recycle Bin…' })));
      m.buttons([]);
      m.setBusy(true);
      const res = await call('move_leftovers', app, mode, confirmWord);
      m.setBusy(false);
      if (!res) {
        m.set(h('div', { class: 'note amber' }, h('strong', { text: 'Nothing was moved. ' }), 'See the message in the corner.'));
        m.buttons([{ label: 'Close', onClick: () => m.close() }, { label: 'Look again', kind: 'primary', onClick: () => step3() }]);
        return;
      }
      changed = true;
      step4(res);
    }

    // ---- step 4: results + purge offer
    function step4(res) {
      at(3);
      const moved = res.moved || [], perm = res.permanent || [], skipped = res.skipped || [];
      const movedBytes = res.moved_bytes ?? sum(moved);
      out.moved = movedBytes;
      const parts = [
        moved.length ? [h('div', { class: 'sub-h ok', text: `Moved to the Recycle Bin — ${plural(moved.length, 'item')}, ${size(movedBytes)}` }), h('div', { class: 'scroll' }, pathList(moved))] : null,
        perm.length ? [h('div', { class: 'sub-h bad', text: `Deleted permanently — ${plural(perm.length, 'item')}, ${size(sum(perm))}` }), h('div', { class: 'scroll' }, pathList(perm, { cls: 'red' }))] : null,
        skipped.length ? [h('div', { class: 'sub-h', text: `Skipped — ${plural(skipped.length, 'item')}` }), h('div', { class: 'scroll' }, pathList(skipped, { showSize: false, reasonKey: 'reason' }))] : null,
        res.registry_removed ? h('div', { class: 'note green', style: { marginTop: '12px' }, text: 'Removed Windows\' uninstall entry. A backup is saved so Undo can restore it.' }) : null,
        forced && res.message ? h('p', { class: 'muted', style: { marginTop: '10px' }, text: res.message }) : null,
      ];
      if (!moved.length || !res.batch_id) {
        m.set(parts, !moved.length && !perm.length ? h('div', { class: 'note', text: 'Nothing was moved.' }) : null);
        m.buttons([{ label: 'Continue', kind: 'primary', onClick: () => summary(res, null) }]);
        return;
      }
      let delBtn;
      const td = typedDelete(v => { delBtn.disabled = !v; }, 'Type delete to confirm');
      m.set(parts,
        h('div', { class: 'note amber', style: { marginTop: '14px' } },
          h('p', {}, 'Your disk space won\'t come back until they\'re gone from the Recycle Bin. ',
            h('b', { text: `Permanently delete these ${size(movedBytes)} now?` }), ' This can\'t be undone.'),
          td.wrap));
      [, delBtn] = m.buttons([
        { label: 'Keep in Recycle Bin', onClick: () => summary(res, null) },
        {
          label: 'Delete permanently', kind: 'danger', disabled: true, onClick: async () => {
            if (!td.ok()) return;
            m.set(h('div', { class: 'wait', role: 'status' }, h('span', { class: 'spinner big', 'aria-hidden': 'true' }), h('b', { text: 'Deleting permanently…' })));
            m.buttons([]);
            m.setBusy(true);
            const pr = await call('bin_purge', res.batch_id, 'delete');
            m.setBusy(false);
            summary(res, pr || { failed: ['purge'], bytes_freed: 0, _error: true });
          },
        },
      ]);
    }

    // ---- step 5: summary
    function summary(res, purge) {
      at(4);
      const fromMove = res ? Math.max(0, (res.free_after || 0) - (res.free_before || 0)) : 0;
      const fromPurge = purge && !purge._error ? (purge.bytes_freed || 0) : 0;
      const freed = fromMove + fromPurge;
      const movedBytes = res ? (res.moved_bytes ?? sum(res.moved)) : 0;
      const kept = res && res.batch_id && movedBytes > 0 && (!purge || purge._error);
      const failed = purge && (purge.failed || []).length;
      m.set(
        h('div', { class: 'result-big', text: `${size(freed)} freed${kept && freed === 0 ? ' yet' : ''}` }),
        kept ? h('p', {}, freed === 0 ? `0 B freed yet — ${size(movedBytes)} is in the Recycle Bin.` : `${size(movedBytes)} is still in the Recycle Bin.`,
          ' Empty it from the Recycle Bin page when you\'re sure.') : null,
        purge && !purge._error ? h('p', { class: 'muted', text: `Permanently deleted ${plural((purge.purged || []).length, 'item')}.` + ((purge.missing || []).length ? ` ${purge.missing.length} were already gone.` : '') }) : null,
        failed ? h('div', { class: 'note amber', text: purge._error ? 'Linis couldn\'t delete them from the Recycle Bin. They are still there.' : `${failed} couldn't be deleted and stay in the Recycle Bin.` }) : null,
        !res ? h('p', { class: 'muted', text: 'Nothing was moved.' }) : null);
      m.buttons([
        kept ? { label: 'Open Recycle Bin page', onClick: () => { m.close(); go('bin'); } } : null,
        { label: 'Done', kind: 'primary', onClick: () => m.close() },
      ].filter(Boolean));
    }

    /** From the chat: the question was answered there, so skip step 1 (and the Start button). */
    function startAuto() {
      const want = auto.mode;
      const ok = want === 'cache' ? cacheOk : want === 'keep_work' ? (removable && hasWork) : removable;
      if (!ok) { step1(); return; }
      mode = want;
      if (mode === 'cache') { step3(); return; }
      devTyped = auto.typed || '';
      if (plan.dev_tool && devTyped !== app) { step2(); return; }   // typed name missing or wrong: ask here
      startUninstall();
    }

    if (preMode === 'force') forceStep();
    else if (auto && auto.mode) startAuto();
    else step1();
  }

  function afterChange() {
    state.apps.data = null;
    state.overview = null;
    refreshBadges();
    if (state.page === 'apps') { drawer.close(); loadApps({}); }
    else if (state.page === 'overview' || state.page === 'bin' || state.page === 'clean') PAGES[state.page].load({});
  }

  // ================================================================== marking (shared by Clean + Assistant)
  function overrideDialog(o) {
    const ev = Array.isArray(o.evidence) ? o.evidence : (o.evidence ? [String(o.evidence)] : []);
    const m = openModal({ title: `Look before ticking ${o.name || 'this file'}` });
    m.set(
      h('p', { text: 'Linis would normally leave this file alone. Here is why:' }),
      h('ul', { class: 'plist amber' }, ev.map(e => h('li', {}, h('span', { text: e }), h('span')))),
      h('p', { class: 'muted small', style: { marginTop: '12px' }, text: 'Ticking only adds it to the list. Nothing is moved until you press Clean, and Undo can bring it back.' }));
    let answer = false;
    m.buttons([
      { label: 'Keep it', kind: 'primary', onClick: () => m.close() },
      { label: 'Tick anyway', onClick: () => { answer = true; m.close(); } },
    ]);
    return m.closed.then(() => answer);
  }

  /** Show refused/warnings, run override dialogs. Returns set of ids that ended up marked. */
  async function handleMarkResult(r, depth = 0) {
    const marked = new Set(r.marked || []);
    for (const x of r.refused || []) toast(`Linis won't tick ${x.name || 'file #' + x.id}: ${reasonsText(x.reasons)}`, 'warn', 9000);
    for (const x of r.warnings || []) toast(`Ticked, but note: ${reasonsText(x.reasons)}`, 'warn', 8000);
    for (const o of r.needs_override || []) {
      if (depth > 0) { toast(`Linis still won't tick ${o.name || 'file #' + o.id}.`, 'warn'); continue; }
      if (await overrideDialog(o)) {
        const r2 = await call('confirm_override', [o.id]);
        if (r2) (await handleMarkResult(r2, depth + 1)).forEach(id => marked.add(id));
      }
    }
    return marked;
  }

  async function handleOverrides(list) {
    for (const o of list || []) {
      if (await overrideDialog(o)) {
        const r = await call('confirm_override', [o.id]);
        if (r) {
          const got = await handleMarkResult(r, 1);
          if (got.size) toast(`Ticked ${o.name || 'the file'}.`, 'ok');
        }
      }
    }
    refreshBadges();
  }

  // ================================================================== CLEAN
  async function loadClean(params = {}) {
    const root = $('#page-clean');
    if (!state.clean.items) clear(root, pageHead('h-clean', 'Clean'), spinnerLine('Loading suggestions…'));
    const [s, hist] = await Promise.all([call('suggestions', 'low'), callRaw('history')]);
    if (!s) {
      if (!state.clean.items) clear(root, pageHead('h-clean', 'Clean'), h('div', { class: 'empty', text: 'Couldn\'t load suggestions.' }));
      return;
    }
    state.clean.items = s.items || [];
    state.clean.history = hist && !hist.error ? (hist.batches || []) : [];
    if (state.page === 'clean') {
      renderClean();
      if (params.section === 'hidden') revealHidden();
      else if (params.section) revealTemp(params.section);
    }
    refreshBadges();
  }

  function renderClean() {
    const root = $('#page-clean');
    const items = state.clean.items;
    const f = state.clean.filters;
    const counts = { high: 0, medium: 0, low: 0 };
    items.forEach(i => { counts[i.confidence] = (counts[i.confidence] || 0) + 1; });
    const tickedItems = items.filter(i => i.marked && i.checked);
    const tickedBytes = sum(tickedItems);
    const shown = items.filter(i => f[i.confidence] !== false);
    const labels = { high: 'Proven', medium: 'Likely', low: 'Maybe' };

    const chips = h('div', { class: 'chips', role: 'group', 'aria-label': 'Show confidence' },
      ['high', 'medium', 'low'].map(k => h('button', {
        class: `chip ${k}`, type: 'button', 'aria-pressed': String(!!f[k]),
        onclick: () => { f[k] = !f[k]; renderClean(); },
      }, labels[k], h('span', { class: 'chip-n', text: String(counts[k] || 0) }))));

    const allShownTicked = shown.length > 0 && shown.every(i => i.marked && i.checked);
    const headBox = h('input', {
      type: 'checkbox', 'aria-label': 'Tick or untick all shown', checked: allShownTicked,
      indeterminate: !allShownTicked && shown.some(i => i.marked && i.checked),
      onchange: async (e) => {
        const want = e.target.checked;
        e.target.disabled = true;
        await setTicked(shown.filter(i => (i.marked && i.checked) !== want), want);
      },
    });

    const tbody = h('tbody', {}, shown.map(it => {
      const on = !!(it.marked && it.checked);
      const box = h('input', {
        type: 'checkbox', checked: on, 'aria-label': `Tick ${it.name}`,
        onchange: async (e) => { e.target.disabled = true; await setTicked([it], e.target.checked); },
      });
      return h('tr', {},
        h('td', { style: { width: '36px' } }, box),
        h('td', { class: 'wrap name-col' }, h('span', { class: 'name-cell' }, iconTile(null, { glyph: fileGlyph(it.name) }),
          h('span', {}, h('span', { class: 'name', text: it.name }), h('span', { class: 'sub path', text: it.path, title: it.path })))),
        h('td', { class: 'num', text: size(it.size) }),
        h('td', {}, h('span', { class: `badge ${it.confidence}`, text: labels[it.confidence] || it.confidence })),
        h('td', { class: 'wrap small' }, it.summary ? h('div', { text: it.summary }) : null,
          (it.reasons || []).length ? h('span', { class: 'sub', text: it.reasons.join('; ') }) : null));
    }));

    const histRows = (state.clean.history || []);
    const byConf = k => items.filter(i => i.confidence === k).reduce((a, i) => a + (i.size || 0), 0);
    const allBytes = sum(items);
    const bin = (state.overview && state.overview.bin) || null;
    const top = h('div', { class: 'clean-top' },
      h('div', { class: 'card' },
        h('div', { class: 'row' }, h('h2', { text: 'What Linis found' }), h('span', { class: 'muted small', text: plural(items.length, 'file') })),
        items.length ? donut([
          { label: 'Proven safe', value: byConf('high'), sub: plural(counts.high || 0, 'file') },
          { label: 'Likely safe', value: byConf('medium'), sub: plural(counts.medium || 0, 'file'), color: 'var(--amber)' },
          { label: 'Maybe', value: byConf('low'), sub: plural(counts.low || 0, 'file'), color: 'var(--c4)' },
        ], [size(allBytes), 'found'], `Suggestions: proven ${size(byConf('high'))}, likely ${size(byConf('medium'))}, maybe ${size(byConf('low'))}`)
          : h('div', { class: 'empty', text: 'No suggestions yet. Run a scan.' })),
      h('div', { class: 'clean-side' },
        statCard('check', 'Ticked to clean', size(tickedBytes), tickedItems.length ? plural(tickedItems.length, 'file') + ' · moved to the Recycle Bin' : 'Nothing ticked yet', null,
          h('button', { class: 'btn primary', type: 'button', disabled: !tickedItems.length, onclick: () => cleanFlow() }, 'Clean selected…'),
          h('button', { class: 'btn', type: 'button', onclick: doQuick }, 'Tick all proven')),
        statCard('bin', 'In Recycle Bin from Linis', bin ? size(bin.linis_bytes) : '—',
          bin && bin.batches ? plural(bin.batches, 'batch', 'batches') + ' · Undo puts the last one back' : 'Nothing from Linis is waiting', null,
          h('button', { class: 'btn', type: 'button', onclick: undoFlow }, 'Undo last clean'),
          h('button', { class: 'btn', type: 'button', onclick: () => go('bin') }, 'Open'))));

    clear(root,
      pageHead('h-clean', 'Clean', 'Tick what should go. Cleaning moves files to the Recycle Bin, and Undo puts them back.',
        h('button', { class: 'btn', type: 'button', 'data-scan-btn': '', onclick: runScan }, 'Scan now')),
      h('div', { class: 'scan-state', 'data-scan-state': '', 'aria-live': 'polite' }),
      top,
      h('section', { class: 'section', 'aria-labelledby': 'h-files' },
        h('div', { class: 'sec-head' }, h('h2', { id: 'h-files', text: 'Your files' }),
          h('span', { class: 'muted small', text: `${shown.length} shown` })),
        h('div', { class: 'toolbar', style: { marginBottom: '12px' } }, chips),
        shown.length ? h('div', { class: 'table-wrap' }, h('table', {},
          h('thead', {}, h('tr', {}, h('th', {}, headBox), h('th', { text: 'File' }), h('th', { class: 'num', text: 'Size' }), h('th', { text: 'Confidence' }), h('th', { text: 'Why' }))),
          tbody))
          : h('div', { class: 'empty', text: items.length ? 'Nothing matches these filters.' : 'No suggestions yet. Run a scan to find things Linis can prove are safe to clean.' })),
      tempSection(),
      hiddenSection(),
      h('section', { class: 'section' },
        h('h2', { text: 'History' }),
        histRows.length ? h('div', { class: 'table-wrap' }, h('table', {},
          h('thead', {}, h('tr', {}, h('th', { text: 'What' }), h('th', { text: 'When' }), h('th', { text: 'Status' }),
            h('th', { class: 'num', text: 'Moved' }), h('th', { class: 'num', text: 'In bin' }), h('th', { class: 'num', text: 'Restored' }), h('th', { class: 'num', text: 'Deleted' }), h('th', { class: 'num', text: 'Size' }))),
          h('tbody', {}, histRows.map(b => h('tr', {},
            h('td', { class: 'wrap' }, h('span', { class: 'name-cell' }, iconTile(null, { glyph: 'broom' }), h('span', { text: b.label || `Batch ${b.id}` }))),
            h('td', { class: 'nowrap', text: ago(b.started_at), title: dateText(b.started_at) }),
            h('td', {}, h('span', { class: 'badge' + (b.status === 'in bin' ? ' high' : ''), text: b.status || '' })),
            h('td', { class: 'num', text: b.recycled ?? 0 }),
            h('td', { class: 'num', text: b.in_bin ?? 0 }),
            h('td', { class: 'num', text: b.restored ?? 0 }),
            h('td', { class: 'num', text: b.purged ?? 0 }),
            h('td', { class: 'num', text: size(b.total_bytes) })))))) : h('div', { class: 'note', text: 'Nothing cleaned yet.' })));
    updateScanUI();
  }

  /** Tick (mark + checked) or untick a list of suggestion items. */
  async function setTicked(list, on) {
    if (!list.length) { renderClean(); return; }
    if (on) {
      const needCheck = list.filter(i => i.marked && !i.checked);
      const needMark = list.filter(i => !i.marked);
      for (const i of needCheck) await call('set_checked', i.id, true);
      if (needMark.length) {
        const r = await call('mark', needMark.map(i => i.id));
        if (r) await handleMarkResult(r);
      }
    } else {
      await call('unmark', list.map(i => i.id));
    }
    await loadClean();
  }

  async function doQuick() {
    const r = await call('quick');
    if (r) toast(r.marked ? `Ticked ${plural(r.marked, 'proven file')} (${size(r.bytes)}).` : 'Nothing new to tick — every proven file is already ticked.', 'ok');
    if (state.page === 'clean') loadClean(); else refreshBadges();
  }

  async function cleanFlow() {
    const m = openModal({ title: 'Clean', wide: true });
    m.set(spinnerLine('Checking every ticked file again…'));
    m.buttons([{ label: 'Cancel', onClick: () => m.close() }]);
    const p = await call('clean_preview');
    if (!p) { m.close(); return; }
    const items = p.items || [];
    const go_ = items.filter(i => !i.reason), skip = items.filter(i => i.reason);
    const goBytes = sum(go_);
    if (!go_.length) {
      m.set(h('p', { text: items.length ? 'None of the ticked files can be cleaned right now:' : 'Nothing is ticked yet.' }),
        skip.length ? h('div', { class: 'scroll' }, pathList(skip, { reasonKey: 'reason' })) : null);
      m.buttons([{ label: 'Close', kind: 'primary', onClick: () => m.close() }]);
      return;
    }
    m.set(
      h('p', { text: 'These files will be moved to the Recycle Bin. You can bring them back with Undo.' }),
      h('div', { class: 'scroll' }, pathList(go_)),
      h('div', { class: 'total-line' }, h('span', { text: 'Total' }), h('span', { text: size(p.total ?? goBytes) })),
      skip.length ? [h('div', { class: 'sub-h', text: `Skipped — ${plural(skip.length, 'file')}` }), h('div', { class: 'scroll' }, pathList(skip, { reasonKey: 'reason' }))] : null,
      p.big_batch ? h('div', { class: 'note amber', style: { marginTop: '12px' } }, h('strong', { text: 'This is a big batch. ' }), 'Take a moment to look through the list before you go on.') : null);
    m.buttons([
      { label: 'Cancel', onClick: () => m.close() },
      {
        label: `Move ${plural(go_.length, 'file')} (${size(p.total ?? goBytes)}) to the Recycle Bin`, kind: 'primary', onClick: async () => {
          m.set(h('div', { class: 'wait', role: 'status' }, h('span', { class: 'spinner big', 'aria-hidden': 'true' }), h('b', { text: 'Moving to the Recycle Bin…' })));
          m.buttons([]);
          m.setBusy(true);
          const r = await callRaw('clean', true);
          m.setBusy(false);
          m.close();
          if (!r || (r.error && !r.batch_id)) { toast(String(r && r.error || 'Cleaning failed. Nothing was moved.'), 'error'); }
          else {
            toast(`Moved ${plural(r.recycled || 0, 'file')} (${size(r.bytes)}) to the Recycle Bin. Undo can bring them back.` +
              ((r.skipped || []).length ? `\n${r.skipped.length} skipped.` : ''), 'ok', 8000);
            if (r.error) toast(String(r.error), 'warn', 9000);
          }
          afterClean();
        },
      },
    ]);
  }

  function afterClean() {
    state.overview = null;
    refreshBadges();
    if (['clean', 'overview', 'bin'].includes(state.page)) PAGES[state.page].load({});
  }

  async function undoFlow() {
    const ok = await confirmDialog({
      title: 'Undo the last clean?',
      message: 'Linis puts the files from its last clean back where they were.',
      ok: 'Undo',
    });
    if (!ok) return;
    const r = await call('undo', null);
    if (!r) return;
    const n = (r.restored || []).length, f = (r.failed || []).length;
    toast(`Restored ${plural(n, 'file')}${r.label ? ` from “${r.label}”` : ''}.` + (f ? `\n${f} couldn't be restored.` : ''), f ? 'warn' : 'ok', 8000);
    afterClean();
  }

  // ================================================================== TEMPORARY FILES & CACHES
  /* Old temp files: the page sends item ids from the current plan and a destination word,
   * never paths (Python re-checks every item right before deleting it). Developer caches:
   * the page sends a tool name, option keys and model names; Python runs fixed commands. */
  const DAY_LABEL = { 1: '1 day', 3: '3 days', 7: '7 days', 30: '30 days', 0: 'Everything not in use' };
  const DAY_ORDER = [1, 3, 7, 30, 0];
  const DEST_LABEL = { permanent: 'Delete permanently', recycle: 'Move to the Recycle Bin' };
  const TEMP_SORT = { size: 'Size', age: 'Age', name: 'Name' };
  let tempBox = null;

  function driveName() { return (state.overview && state.overview.disk && state.overview.disk.drive) || 'C:'; }

  /** The persistent section element (kept across Clean re-renders, so progress and ticks survive). */
  function tempSection() {
    if (!tempBox) tempBox = h('section', { class: 'tc-section', id: 'temp-caches', 'aria-labelledby': 'h-tc' });
    const T = state.temp;
    if (!T.loaded) { T.loaded = true; renderTempSection(); loadTempData(); }
    else renderTempSection();
    return tempBox;
  }

  async function loadTempData() {
    const T = state.temp;
    const [res, st, sp, cp, kp] = await Promise.all([callRaw('temp_scan_result'), callRaw('temp_settings_get'),
      callRaw('temp_scan_progress'), callRaw('temp_clean_progress'), callRaw('caches_progress')]);
    if (st && !st.error) {
      T.settings = st;
      if (DAY_ORDER.includes(st.older_days)) T.days = st.older_days;
      if (DEST_LABEL[st.destination]) T.dest = st.destination;
    }
    if (res && !res.error && res.has_plan) setTempPlan(res);
    if (T.plan) T.open = true;
    renderTempSection();
    if (sp && sp.running && !tsTimer) { T.scan = sp; renderTempSection(); watchTempScan(); }
    if (cp && cp.running && !tcWatching) watchTempClean();
    if (kp && kp.running && !ccTimer) { T.cacheJob = kp; watchCaches(); }
  }

  function setTempPlan(res) {
    const T = state.temp;
    const prev = T.plan;
    T.plan = res;
    // Everything is selected after a new scan; a refreshed list keeps the user's choices.
    const ids = new Set((res.items || []).map(i => i.id));
    if (!prev || prev.created_at !== res.created_at) { T.sel = ids; T.restSel = true; }
    else T.sel = new Set([...T.sel].filter(id => ids.has(id)));
  }

  async function reloadTempPlan() {
    const r = await callRaw('temp_scan_result');
    if (r && !r.error) { if (r.has_plan) setTempPlan(r); else state.temp.plan = null; }
    renderTempSection();
  }

  function revealTemp(which) {
    const T = state.temp;
    T.open = true;
    renderTempSection();
    setTimeout(() => {
      const el = (tempBox && $(which === 'caches' ? '#caches-card' : '#temp-card', tempBox)) || tempBox;
      if (el) el.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }, 30);
  }

  function renderTempSection() {
    if (!tempBox) return;
    const T = state.temp;
    const scanning = !!(T.scan && T.scan.running);
    if (!T.plan && !T.open && !scanning) {
      clear(tempBox, compactTempRow());
      return;
    }
    if (!T.caches && !T.cachesLoading) loadCaches(false);
    clear(tempBox,
      h('div', { class: 'tc-head' },
        h('h2', { id: 'h-tc', text: 'Temporary files & caches' }),
        h('span', { class: 'muted small', text: 'Leftovers programs threw away, and caches your developer tools can rebuild.' })),
      tempCard(),
      cachesCard());
    updateTempScanUI();
    updateTempFoot();
  }

  function compactTempRow() {
    const t = (state.overview && state.overview.temp) || {};
    const known = !!t.from;
    return h('div', { class: 'card tc-compact' },
      h('div', { class: 'row', style: { flexWrap: 'wrap' } },
        h('div', { style: { minWidth: 0 } },
          h('div', { class: 'card-title', id: 'h-tc', text: 'Temporary files & caches' }),
          h('div', {}, known && t.old_bytes
            ? [h('b', { text: `About ${size(t.old_bytes)}` }), h('span', { class: 'muted', text: ' of old temporary files' + (t.from === 'storage' ? ' (from the storage report)' : '') })]
            : h('span', { class: 'muted', text: 'Not scanned yet. Scanning only reads; nothing is deleted until you press Clean up.' }))),
        h('div', { class: 'toolbar' },
          h('button', { class: 'btn ghost', type: 'button', onclick: () => revealTemp('caches') }, 'Developer caches'),
          h('button', { class: 'btn primary', type: 'button', onclick: () => { state.temp.open = true; startTempScan(); } }, 'Scan temp files'))));
  }

  // ---- the temp card
  function tempCard() {
    const T = state.temp;
    const P = T.plan;
    const scanning = !!(T.scan && T.scan.running);
    const daySel = h('select', { 'aria-label': 'Which files', disabled: scanning, onchange: e => setTempPicker('older_days', Number(e.target.value)) },
      DAY_ORDER.map(d => h('option', { value: String(d), selected: T.days === d }, d === 0 ? DAY_LABEL[d] : `Older than ${DAY_LABEL[d]}`)));
    const destSel = h('select', { 'aria-label': 'Where they go', onchange: e => setTempPicker('destination', e.target.value) },
      Object.entries(DEST_LABEL).map(([k, v]) => h('option', { value: k, selected: T.dest === k }, v)));
    const controls = h('div', { class: 'tc-controls' },
      h('label', { class: 'tc-pick' }, h('span', { text: 'Which' }), daySel),
      h('label', { class: 'tc-pick' }, h('span', { text: 'Then' }), destSel),
      h('button', { class: 'btn ' + (P ? '' : 'primary'), type: 'button', 'data-temp-scan-btn': '', disabled: scanning, onclick: () => startTempScan() }, P ? 'Scan again' : 'Scan'),
      h('span', { class: 'spacer' }),
      h('button', { class: 'btn ghost small', type: 'button', onclick: openTempSettings }, 'Settings'));
    const kids = [
      h('div', { class: 'row' }, h('div', { class: 'card-title', style: { margin: 0 }, text: 'Old temporary files' }),
        P ? h('span', { class: 'muted small', title: dateText(P.created_at), text: (P.earlier ? 'From an earlier scan, ' : 'Scanned ') + ago(P.created_at) }) : null),
      controls,
      T.days === 0 ? h('div', { class: 'note amber', style: { marginTop: '10px' } }, 'Everything not in use: brand-new files too, if no program has them open. Programs may need to download or rebuild some of them.') : null,
      P && P.days !== T.days && !scanning ? h('div', { class: 'note', style: { marginTop: '10px' } }, `The list below is for ${P.days === 0 ? 'everything not in use' : 'files older than ' + DAY_LABEL[P.days]}. Scan again to use the new age.`) : null,
      h('div', { class: 'tc-progress', 'data-temp-progress': '', hidden: true }),
    ];
    if (!P) {
      kids.push(h('div', { class: 'empty', style: { padding: '22px 10px 8px' }, text: scanning ? 'Looking through your Temp folder… It only reads; nothing is changed.' : 'Scan to see what can go. Scanning only reads.' }));
      return h('div', { class: 'card tc-card', id: 'temp-card' }, kids);
    }
    const t = P.totals || {};
    const dayWord = P.days === 0 ? null : `newer than ${DAY_LABEL[P.days]}`;
    kids.push(h('div', { class: 'tc-totals' },
      h('span', {}, h('b', { text: size(t.old_bytes) }), ' can go'),
      dayWord ? h('span', {}, h('b', { text: size(t.new_bytes) }), ' ' + dayWord) : null,
      h('span', {}, h('b', { text: size(t.in_use_bytes) }), ' in use'),
      h('span', {}, h('b', { text: size(t.never_bytes) }), ' in Never')));
    if ((P.sources || []).length) kids.push(sourcesStrip(P.sources));
    if (!(P.items || []).length) {
      kids.push(h('div', { class: 'empty', style: { padding: '18px 10px 6px' }, text: 'Nothing old enough to go. Pick a shorter age and scan again.' }));
    } else {
      kids.push(tempListTools(P), tempTable(P));
      if (P.more) {
        const box = h('input', { type: 'checkbox', checked: T.restSel, onchange: e => { T.restSel = e.target.checked; updateTempFoot(); } });
        kids.push(h('label', { class: 'tc-rest' }, box,
          h('span', {}, `…and ${plural(P.more, 'smaller item')} (${size(P.more_bytes)}), not listed`)));
      }
      kids.push(tempFoot());
    }
    if ((P.in_use || []).length) {
      kids.push(h('details', { class: 'tc-inuse' },
        h('summary', {}, `In use: left alone (${size(t.in_use_bytes)})`),
        h('ul', { class: 'plist' }, P.in_use.map(u => h('li', {},
          h('span', { class: 'path', text: u.name }), h('span', { class: 'num', text: size(u.size) }),
          u.why ? h('span', { class: 'why', text: u.why }) : null)))));
    }
    return h('div', { class: 'card tc-card', id: 'temp-card' }, kids);
  }

  async function setTempPicker(key, value) {
    const T = state.temp;
    if (key === 'older_days') T.days = value; else T.dest = value;
    renderTempSection();
    const r = await call('temp_settings_set', key, value);   // remembered (the weekly clean uses them too)
    if (r) T.settings = r;
  }

  function sourcesStrip(sources) {
    const max = Math.max(1, ...sources.map(s => s.old_bytes || 0));
    return h('div', { class: 'src-wrap' },
      h('div', { class: 'sub-h', text: 'Biggest sources' }),
      h('ul', { class: 'src-strip', 'aria-label': 'Biggest sources' },
        sources.map(s => h('li', { class: 'src' },
          h('div', { class: 'src-name' }, h('span', { class: 'name', text: s.name, title: s.name }),
            h('span', { class: 'muted', text: s.owner || 'Unknown program' })),
          h('div', { class: 'bar', 'aria-hidden': 'true' }, h('span', { style: { width: Math.max(1, (s.old_bytes / max) * 100) + '%' } })),
          h('span', { class: 'num', text: size(s.old_bytes) })))));
  }

  function tempListTools(P) {
    const T = state.temp;
    return h('div', { class: 'toolbar tc-listtools' },
      h('button', { class: 'btn small', type: 'button', onclick: () => { T.sel = new Set(P.items.map(i => i.id)); T.restSel = true; renderTempSection(); } }, 'Select all'),
      h('button', { class: 'btn small', type: 'button', onclick: () => { T.sel = new Set(); T.restSel = false; renderTempSection(); } }, 'Select none'),
      h('span', { class: 'spacer' }),
      h('span', { class: 'muted small', text: 'Sort by' }),
      h('div', { class: 'chips', role: 'group', 'aria-label': 'Sort by' }, Object.entries(TEMP_SORT).map(([k, v]) =>
        h('button', { class: 'chip', type: 'button', 'aria-pressed': String(T.sort === k), onclick: () => { T.sort = k; renderTempSection(); } }, v))));
  }

  function sortedTempItems(P) {
    const list = (P.items || []).slice();
    const s = state.temp.sort;
    if (s === 'age') list.sort((a, b) => (a.newest || 0) - (b.newest || 0));
    else if (s === 'name') list.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base', numeric: true }));
    else list.sort((a, b) => b.size - a.size);
    return list;
  }

  function tempTable(P) {
    const T = state.temp;
    const roots = P.roots || [];
    const head = h('input', { type: 'checkbox', 'aria-label': 'Select all listed', 'data-temp-all': '',
      onchange: e => {
        T.sel = e.target.checked ? new Set(P.items.map(i => i.id)) : new Set();
        $$('[data-temp-id]', tempBox).forEach(b => { b.checked = e.target.checked; });
        updateTempFoot();
      } });
    const rows = sortedTempItems(P).map(it => {
      const box = h('input', { type: 'checkbox', checked: T.sel.has(it.id), 'data-temp-id': String(it.id), 'aria-label': `Select ${it.name}`,
        onchange: e => { if (e.target.checked) T.sel.add(it.id); else T.sel.delete(it.id); updateTempFoot(); } });
      const where = it.root > 0 && roots[it.root] ? 'Windows\\Temp › ' : '';
      return h('tr', {},
        h('td', { style: { width: '34px' } }, box),
        h('td', { class: 'wrap' }, h('div', { class: 'tc-name' }, icon(it.is_dir ? 'folder' : 'file', it.is_dir ? 'folder' : ''), h('span', { text: where + it.name })),
          it.owner ? h('span', { class: 'sub', text: it.owner }) : null),
        h('td', { class: 'num', text: size(it.size) }),
        h('td', { class: 'nowrap muted', text: ago(it.newest), title: dateText(it.newest) }),
        h('td', { class: 'num muted', text: Number(it.files || 0).toLocaleString() }),
        h('td', { style: { width: '1%' } }, h('button', { class: 'btn ghost small', type: 'button', title: `Never touch the folder ${it.top}`, 'aria-label': `Never touch ${it.top}`, onclick: () => neverTouch(it) }, 'Never touch')));
    });
    return h('div', { class: 'table-wrap tc-table' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, head), h('th', { text: 'Item (inside Temp)' }), h('th', { class: 'num', text: 'Size' }),
        h('th', { text: 'Last changed' }), h('th', { class: 'num', text: 'Files' }), h('th', {}, h('span', { class: 'sr-only', text: 'Never touch' })))),
      h('tbody', {}, rows)));
  }

  function tempSelection() {
    const T = state.temp, P = T.plan;
    if (!P) return { ids: [], bytes: 0, count: 0 };
    const picked = (P.items || []).filter(i => T.sel.has(i.id));
    const ids = picked.map(i => i.id);
    let bytes = sum(picked);
    if (T.restSel && P.more) { ids.push(...(P.more_ids || [])); bytes += P.more_bytes || 0; }
    return { ids, bytes, count: ids.length };
  }

  function tempFoot() {
    return h('div', { class: 'tc-foot', 'data-temp-foot': '' },
      h('span', { class: 'tc-sel', 'data-temp-sel': '' }),
      h('button', { class: 'btn danger', type: 'button', 'data-temp-clean': '', onclick: () => openTempConfirm() }, 'Clean up…'));
  }

  function updateTempFoot() {
    if (!tempBox) return;
    const T = state.temp, P = T.plan;
    const s = tempSelection();
    const busy = !!(T.clean && T.clean.running) || !!(T.scan && T.scan.running);
    const lab = $('[data-temp-sel]', tempBox);
    if (lab) clear(lab, h('b', { text: `${s.count.toLocaleString()} selected` }), h('span', { class: 'muted', text: ' · ' }), h('b', { text: size(s.bytes) }),
      h('span', { class: 'muted', text: T.dest === 'recycle' ? ' → Recycle Bin' : ' → deleted permanently' }));
    const btn = $('[data-temp-clean]', tempBox);
    if (btn) btn.disabled = !s.count || busy;
    const all = $('[data-temp-all]', tempBox);
    if (all && P) {
      const n = (P.items || []).filter(i => T.sel.has(i.id)).length;
      all.checked = n > 0 && n === P.items.length;
      all.indeterminate = n > 0 && n < P.items.length;
    }
  }

  // ---- scan
  let tsTimer = null, tsBusy = false;
  async function startTempScan() {
    const T = state.temp;
    if (T.scan && T.scan.running) return;
    T.open = true;
    const r = await call('temp_scan_start', T.days, null);
    if (!r) { T.autoConfirm = false; renderTempSection(); return; }
    T.scan = { running: true, i: 0, n: 0, current_name: '' };
    renderTempSection();
    watchTempScan();
  }

  function watchTempScan() {
    if (!tsTimer) tsTimer = setInterval(pollTempScan, 600);
    pollTempScan();
  }

  async function pollTempScan() {
    if (tsBusy) return;
    tsBusy = true;
    const p = await callRaw('temp_scan_progress');
    tsBusy = false;
    if (!p || p.error) return;
    const T = state.temp;
    T.scan = p;
    updateTempScanUI();
    if (p.running) return;
    clearInterval(tsTimer);
    tsTimer = null;
    if (p.error) toast(String(p.error), 'error');
    else if (p.cancelled) toast('Scan stopped. The list shows the last full scan.', 'warn');
    await reloadTempPlan();
    state.overview = null;
    refreshBadges();
    if (T.autoConfirm) {
      T.autoConfirm = false;
      if (!p.error && !p.cancelled && T.plan && (T.plan.items || []).length) {
        T.sel = new Set(T.plan.items.map(i => i.id)); T.restSel = true;
        renderTempSection();
        openTempConfirm();
      } else if (!p.error && !p.cancelled) toast('Nothing old enough to go.', 'info');
    }
  }

  function updateTempScanUI() {
    if (!tempBox) return;
    const T = state.temp;
    const p = T.scan;
    const running = !!(p && p.running);
    $$('[data-temp-scan-btn]', tempBox).forEach(b => {
      b.disabled = running;
      clear(b, running ? [h('span', { class: 'spinner', 'aria-hidden': 'true' }), 'Scanning…'] : [T.plan ? 'Scan again' : 'Scan']);
    });
    const box = $('[data-temp-progress]', tempBox);
    if (!box) return;
    if (!running) { clear(box); box.hidden = true; return; }
    box.hidden = false;
    progressInto(box, p, 'Temp scan', p.n ? `${p.i.toLocaleString()} of ${p.n.toLocaleString()}` + (p.current_name ? ` · ${p.current_name}` : '') : 'Starting…',
      async () => { const r = await call('temp_scan_cancel'); if (r && r.running) toast('Stopping the scan…', 'info', 2500); });
    updateTempFoot();
  }

  /** A progress bar + text + Cancel inside `box` (built once, then updated in place). */
  function progressInto(box, p, label, text, onCancel) {
    let bar = $('.progress', box);
    if (!bar) {
      bar = h('div', { class: 'progress', role: 'progressbar', 'aria-label': label, 'aria-valuemin': '0', 'aria-valuemax': '100' }, h('span'));
      clear(box, bar, h('div', { class: 'row' }, h('span', { class: 'progress-text' }),
        onCancel ? h('button', { class: 'btn small', type: 'button', onclick: onCancel }, 'Cancel') : null));
    }
    const pct = p.n ? Math.min(100, (p.i / p.n) * 100) : 0;
    bar.setAttribute('aria-valuenow', pct.toFixed(0));
    bar.setAttribute('aria-valuetext', text);
    bar.classList.toggle('indeterminate', !p.n);
    $('span', bar).style.width = (p.n ? pct : 100) + '%';
    $('.progress-text', box).textContent = text;
  }

  // ---- clean
  async function openTempConfirm() {
    const T = state.temp;
    if (T.clean && T.clean.running) return;
    const s = tempSelection();
    if (!s.count) { toast('Select at least one item to clean.', 'warn'); return; }
    const perm = T.dest !== 'recycle';
    const X = size(s.bytes);
    const extra = h('p', { class: 'muted small', text: `${plural(s.count, 'item')} from your Temp folder${(T.plan.roots || []).length > 1 ? 's' : ''}. Each one is checked again right before it goes.` });
    const ok = await confirmDialog(perm ? {
      title: `Delete ${X} of old temporary files permanently?`,
      message: 'Programs threw these away. They don\'t go to the Recycle Bin and can\'t be undone. Files in use are skipped.',
      ok: `Delete ${X}`, danger: true, extra,
    } : {
      title: `Move ${X} of old temporary files to the Recycle Bin?`,
      message: 'You can restore them with Undo until the bin is emptied. Space comes back only after emptying.',
      ok: `Move ${X}`, extra,
    });
    if (!ok) return;
    const r = await call('temp_clean_start', s.ids, T.dest);
    if (!r) return;
    T.clean = { running: true, i: 0, n: r.items || s.count };
    updateTempFoot();
    watchTempClean();
  }

  let tcWatching = false;
  function watchTempClean() {
    if (tcWatching) return;
    tcWatching = true;
    const T = state.temp;
    const m = openModal({ title: T.dest === 'recycle' ? 'Moving old temporary files…' : 'Deleting old temporary files…' });
    const box = h('div', { class: 'tc-progress' });
    m.set(h('p', { class: 'muted', text: 'Each item is checked again right before it goes. Files in use are skipped.' }), box);
    m.buttons([]);
    m.setBusy(true);
    let asked = false, polling = false, timer = null;
    const tick = async () => {
      if (polling) return;
      polling = true;
      const p = await callRaw('temp_clean_progress');
      if (!p || p.error) { polling = false; return; }
      T.clean = p;
      progressInto(box, p, 'Cleaning', p.checking ? (p.i < p.n ? `Checking ${p.i.toLocaleString()} of ${p.n.toLocaleString()} before deleting anything…` : 'Looking for files in use…') : p.n ? `${p.i.toLocaleString()} of ${p.n.toLocaleString()}` + (p.current_name ? ` · ${p.current_name}` : '') : 'Checking…',
        async () => { await call('temp_clean_cancel'); toast('Stopping after the current file…', 'info', 2500); });
      if (p.overflow && !asked) {
        asked = true;
        const yes = await confirmDialog({
          title: `${size(p.overflow)} doesn't fit in the Recycle Bin. Delete that part permanently?`,
          message: 'The rest still goes to the Recycle Bin. What is deleted permanently can\'t be restored. If you say no, nothing is deleted.',
          ok: `Delete ${size(p.overflow)} permanently`, cancel: 'No, keep it all', danger: true,
        });
        await callRaw('temp_overflow_answer', yes);
      } else if (!p.overflow) asked = false;
      polling = false;
      if (p.running) return;
      clearInterval(timer);
      tcWatching = false;
      m.setBusy(false);
      m.close();
      finishTempClean(p);
    };
    timer = setInterval(tick, 500);
    tick();
  }

  function finishTempClean(p) {
    const T = state.temp;
    T.clean = null;
    if (p.error) toast(String(p.error), 'error');
    const r = p.result;
    if (r) {
      const drive = driveName();
      let msg;
      if (r.declined) msg = 'Nothing was deleted.';
      else if (r.bytes_freed > 0) msg = `Freed ${size(r.bytes_freed)}` + (r.free_after ? ` (${drive} now ${size(r.free_after)} free).` : '.');
      else msg = r.message || 'Done.';
      if (r.recycled && !r.declined) msg += `\n${plural(r.recycled, 'item')} went to the Recycle Bin. Space comes back after emptying it.`;
      const extra = [];
      if (r.locked_files) extra.push(`${plural(r.locked_files, 'file')} in use were left`);
      if (r.skipped_count) extra.push(`${plural(r.skipped_count, 'item')} skipped`);
      if (r.cancelled) extra.push('stopped early');
      if (extra.length) msg += '\n' + extra.join(' · ') + '.';
      const why = (r.skipped || []).slice(0, 3).map(s => `${s.name}: ${s.why}`);
      if (why.length && !r.declined) msg += '\n' + why.join('\n');
      toast(msg, r.declined || r.cancelled || r.skipped_count ? 'warn' : 'ok', 11000);
    }
    state.overview = null;
    refreshBadges();
    reloadTempPlan();
    if (state.page === 'clean') loadClean();
    else if (state.page === 'overview') loadOverview();
  }

  // ---- never touch + settings
  async function neverTouch(it) {
    const ok = await confirmDialog({
      title: `Never touch “${it.top}”?`,
      message: `Linis will leave the folder ${it.top} in Temp alone from now on: in every scan and in the weekly clean. You can take it off the list in Settings.`,
      ok: 'Never touch it',
    });
    if (!ok) return;
    const r = await call('temp_never_add', it.id);
    if (!r) return;
    toast(`${r.name} is on the Never touch list. ${size(r.bytes)} came off the list below.`, 'ok');
    await reloadTempPlan();
  }

  async function openTempSettings() {
    const m = openModal({ title: 'Temporary files settings' });
    m.set(spinnerLine('Loading…'));
    m.buttons([{ label: 'Close', kind: 'primary', onClick: () => m.close() }]);
    const s0 = await call('temp_settings_get');
    if (!s0) { m.close(); return; }
    state.temp.settings = s0;
    const fill = (s) => {
      const sw = (id, on, title, sub, onChange) => {
        const input = h('input', { type: 'checkbox', id, role: 'switch', checked: !!on, 'aria-checked': String(!!on) });
        input.onchange = async () => {
          input.disabled = true;
          const r = await onChange(input.checked);
          input.disabled = false;
          if (!r) { input.checked = !input.checked; return; }
          state.temp.settings = r;
          fill(r);
        };
        return h('label', { class: 'switch-row tc-switch', for: id },
          h('span', {}, h('b', { text: title }), h('span', { class: 'sub', style: { display: 'block' }, text: sub })),
          h('span', { class: 'switch' }, input, h('span', { class: 'knob', 'aria-hidden': 'true' })));
      };
      m.set(
        sw('tc-win', s.windows, `Clean ${s.windows_temp || 'C:\\Windows\\Temp'} too`,
          'Windows shows its admin prompt each time. If you say no there, that part is skipped. Scan again after changing this.',
          on => call('temp_settings_set', 'windows', on)),
        sw('tc-auto', s.auto === 'weekly', 'Weekly auto-clean',
          'Runs on Sundays with your saved age, destination and Never list. It never uses "everything not in use" and never touches Windows\\Temp. It skips itself when C: is nearly full or another cleanup is running. Turning it off removes the task.',
          async on => {
            const r = await call('temp_settings_set', 'auto', on ? 'weekly' : 'off');
            if (r) toast(on ? 'Weekly temp clean is on. It runs on Sundays.' : 'Weekly temp clean is off. The task was removed.', 'ok');
            return r;
          }),
        s.auto === 'weekly' ? h('div', { class: 'note', style: { marginTop: '8px' } },
          `The weekly clean uses: ${s.older_days ? 'older than ' + DAY_LABEL[s.older_days] : 'older than 7 days'}, ${s.destination === 'recycle' ? 'to the Recycle Bin' : 'deleted permanently'}.`) : null,
        h('div', { class: 'sub-h', text: 'Never touch' }),
        (s.never || []).length
          ? h('ul', { class: 'plist' }, s.never.map((p, i) => h('li', {},
            h('span', { class: 'path', text: p }),
            h('button', { class: 'btn ghost small', type: 'button', 'aria-label': `Remove ${p} from Never touch`, onclick: async () => {
              const r = await call('temp_never_remove', i);
              if (r) { state.temp.settings = r; fill(r); toast('Removed from Never touch. Scan again to see it.', 'ok'); }
            } }, 'Remove'))))
          : h('div', { class: 'note', text: 'Nothing yet. Use "Never touch" on a row to keep a folder out of every clean.' }));
    };
    fill(s0);
  }

  // ---- developer caches
  let ccTimer = null, ccBusy = false, ccAsked = false;
  async function loadCaches(refresh) {
    const T = state.temp;
    if (T.cachesLoading) return;
    T.cachesLoading = true;
    renderCachesCard();
    const r = await call('caches_list', !!refresh);
    T.cachesLoading = false;
    if (r) T.caches = r;
    renderCachesCard();
    if (r && r.stale) loadCaches(true);   // shown from last time: measure again behind it
  }

  function cachesCard() {
    return h('div', { class: 'card tc-card', id: 'caches-card' }, cachesCardKids());
  }

  function renderCachesCard() {
    const card = tempBox && $('#caches-card', tempBox);
    if (card) clear(card, cachesCardKids());
  }

  function cachesCardKids() {
    const T = state.temp;
    const C = T.caches;
    const job = T.cacheJob && T.cacheJob.running ? T.cacheJob : null;
    const head = h('div', { class: 'row' },
      h('div', { class: 'card-title', style: { margin: 0 }, text: 'Developer caches' }),
      h('div', { class: 'toolbar' },
        C ? h('span', { class: 'muted small', text: `${size(C.total)} in total · ${T.cachesLoading ? 'measuring again…' : `measured ${ago(C.measured_at)}`}` }) : null,
        h('button', { class: 'btn ghost small', type: 'button', disabled: T.cachesLoading || !!job, onclick: () => loadCaches(true) }, 'Measure again')));
    if (!C) return [head, T.cachesLoading ? spinnerLine('Asking your developer tools how big their caches are…') : h('div', { class: 'note', style: { marginTop: '10px' }, text: 'Couldn\'t read the caches.' })];
    const rows = (C.caches || []).slice().sort((a, b) => (Number(b.available) - Number(a.available)) || (b.size - a.size));
    return [head,
      h('p', { class: 'muted small', style: { margin: '6px 0 10px' }, text: 'Each tool clears its own cache with its own command. Programs download what they need again.' }),
      h('ul', { class: 'cache-list' }, rows.map(c => cacheRow(c, job)))];
  }

  function cacheRow(c, job) {
    const T = state.temp;
    const mine = !!(job && job.tool === c.tool);
    const hasItems = Array.isArray(c.items);
    const clearable = c.available && (!!c.command || (hasItems && c.items.length > 0));
    const sel = T.cacheSel[c.tool] || (T.cacheSel[c.tool] = new Set());
    let action;
    if (!c.available) action = h('button', { class: 'btn small', type: 'button', disabled: true, title: 'Not installed' }, 'Clear…');
    else if (mine) action = h('span', { class: 'cache-busy', role: 'status' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), 'Clearing…');
    else if (!clearable) action = h('span', { class: 'muted small', text: c.hint ? 'See the note' : '—' });
    else action = h('button', { class: 'btn small', type: 'button', disabled: !!job || (hasItems && !sel.size), 'data-cache-clear': c.tool,
      'aria-label': hasItems ? `Remove the selected ${c.label}` : `Clear the ${c.label}`, onclick: () => cacheClearFlow(c.tool) }, hasItems ? 'Remove selected…' : 'Clear…');
    const details = [];
    if (c.available && hasItems && c.items.length) {
      const open = !!T.cacheOpen[c.tool];
      details.push(h('button', { class: 'link-btn small cache-toggle', type: 'button', 'aria-expanded': String(open), onclick: () => { T.cacheOpen[c.tool] = !open; renderCachesCard(); } },
        `${open ? '▾' : '▸'} ${plural(c.items.length, 'model')}${sel.size ? ` · ${sel.size} selected` : ''}`));
      if (open) details.push(h('ul', { class: 'cache-models' }, c.items.map(it => h('li', {},
        h('label', {}, h('input', { type: 'checkbox', checked: sel.has(it.name), disabled: !!job, onchange: e => { if (e.target.checked) sel.add(it.name); else sel.delete(it.name); renderCachesCard(); } }),
          h('span', { class: 'mono', text: it.name }), it.detail ? h('span', { class: 'muted small', text: it.detail }) : null),
        h('span', { class: 'num', text: size(it.size) })))));
    }
    if (c.available) {
      const opts = T.cacheOpts[c.tool] || (T.cacheOpts[c.tool] = {});
      for (const [k, label] of Object.entries(c.options || {})) {
        details.push(h('label', { class: 'cache-opt' }, h('input', { type: 'checkbox', checked: !!opts[k], disabled: !!job, onchange: e => { opts[k] = e.target.checked; } }), h('span', { text: label })));
      }
    }
    if (c.hint && c.available) details.push(h('div', { class: 'cache-hint', text: c.hint }));
    return h('li', { class: 'cache-row' + (c.available ? '' : ' off') + (mine ? ' busy' : '') },
      h('div', { class: 'cache-main' },
        h('div', {}, h('b', { text: c.label }), !c.available ? h('span', { class: 'muted small', text: '  not installed' }) : c.note ? h('span', { class: 'muted small', text: '  ' + c.note }) : null),
        c.path ? h('div', { class: 'path', text: c.path }) : null,
        details),
      h('span', { class: 'num cache-size', text: c.available ? size(c.size) : '—' }),
      h('div', { class: 'cache-act' }, action));
  }

  async function cacheClearFlow(tool) {
    const T = state.temp;
    if (!T.caches) await loadCaches(false);
    const c = ((T.caches && T.caches.caches) || []).find(x => x.tool === tool);
    if (!c) { toast(`Linis doesn't know a cache called “${tool}”.`, 'warn'); return; }
    if (!c.available) { toast(`${c.label} isn't installed on this laptop.`, 'warn'); return; }
    if (T.cacheJob && T.cacheJob.running) { toast('A cache is being cleared. Wait for it to finish.', 'warn'); return; }
    const hasItems = Array.isArray(c.items);
    const items = hasItems ? Array.from(T.cacheSel[tool] || []) : null;
    if (hasItems && !items.length) { T.cacheOpen[tool] = true; renderCachesCard(); toast('Tick the models to remove first.', 'info'); return; }
    const opts = {};
    for (const [k, v] of Object.entries(T.cacheOpts[tool] || {})) if (v) opts[k] = true;
    const cmd = await call('caches_commands', tool, opts, items);
    if (!cmd) return;
    const cmds = cmd.commands || [];
    const extra = h('div', {},
      hasItems ? h('ul', { class: 'plist', style: { marginBottom: '10px' } }, (cmd.items || []).map(i => h('li', {}, h('span', { class: 'mono', text: i.name }), h('span', { class: 'num', text: size(i.size) })))) : null,
      cmds.length
        ? [h('div', { class: 'sub-h', style: { marginTop: '4px' }, text: cmds.length > 1 ? 'Linis runs these commands' : 'Linis runs this command' }),
          h('div', { class: 'cmd-list' }, cmds.map(x => h('code', { text: x })))]
        : h('div', { class: 'note', text: 'Linis deletes the selected model folders inside the Hugging Face hub folder itself: to the Recycle Bin if they fit, otherwise it asks before deleting them for good.' }),
      c.hint ? h('p', { class: 'muted small', style: { marginTop: '10px' }, text: c.hint }) : null);
    const ok = await confirmDialog(hasItems ? {
      title: `Remove ${plural(items.length, 'model')} (${size(cmd.bytes)})?`,
      message: items.length === 1 ? 'It is deleted from this laptop. You can download it again later.' : 'They are deleted from this laptop. You can download them again later.',
      ok: `Remove ${plural(items.length, 'model')}`, danger: true, extra,
    } : {
      title: `Clear the ${c.label}${/cache/i.test(c.label) ? '' : ' cache'} (${size(cmd.bytes)})?`,
      message: 'The tool deletes its own downloaded copies. Your projects are not touched; the next install downloads what it needs again.',
      ok: 'Clear cache', danger: true, extra,
    });
    if (!ok) return;
    const r = await call('caches_clear', tool, opts, items);
    if (!r) return;
    T.cacheJob = { running: true, tool };
    renderCachesCard();
    watchCaches();
  }

  function watchCaches() {
    if (!ccTimer) ccTimer = setInterval(pollCaches, 600);
    pollCaches();
  }

  async function pollCaches() {
    if (ccBusy) return;
    ccBusy = true;
    const p = await callRaw('caches_progress');
    if (!p || p.error) { ccBusy = false; return; }
    const T = state.temp;
    T.cacheJob = p;
    if (p.overflow && !ccAsked) {
      ccAsked = true;
      const yes = await confirmDialog({
        title: `${size(p.overflow)} doesn't fit in the Recycle Bin. Delete the selected models permanently?`,
        message: 'They can\'t be restored, but you can download them again. If you say no, nothing is deleted.',
        ok: `Delete ${size(p.overflow)} permanently`, cancel: 'No, keep them', danger: true,
      });
      await callRaw('caches_overflow_answer', yes);
    } else if (!p.overflow) ccAsked = false;
    ccBusy = false;
    if (p.running) return;
    clearInterval(ccTimer);
    ccTimer = null;
    T.cacheJob = null;
    if (p.error) toast(String(p.error), 'error');
    const r = p.result;
    if (r) {
      toast((r.message || (r.ok ? 'Done.' : 'It didn\'t work.')) + (r.bytes_freed ? `\nFreed ${size(r.bytes_freed)}.` : ''),
        r.ok ? (r.partial ? 'warn' : 'ok') : 'error', 9000);
      if (r.tool && T.cacheSel[r.tool]) T.cacheSel[r.tool].clear();
    }
    state.overview = null;
    loadCaches(true);
  }

  /** From the assistant: open the Clear confirm for one tool, with its models / options pre-ticked. */
  async function pendingCacheClear(o) {
    const T = state.temp;
    const tool = (o.tools || [])[0];
    if (!tool) { revealTemp('caches'); return; }
    go('clean', { section: 'caches' });
    if (!T.caches) await loadCaches(false);
    const c = ((T.caches && T.caches.caches) || []).find(x => x.tool === tool);
    if (c && Array.isArray(c.items)) { T.cacheSel[tool] = new Set((o.models || []).filter(m => c.items.some(i => i.name === m))); T.cacheOpen[tool] = true; }
    if (c && o.docker_all) { T.cacheOpts[tool] = Object.fromEntries(Object.keys(c.options || {}).map(k => [k, true])); }
    renderCachesCard();
    revealTemp('caches');
    cacheClearFlow(tool);
  }

  // ================================================================== BIG HIDDEN FILES
  /* Hibernation file, WSL/Docker disk images, Windows Update leftovers… The page sends an item
   * key, an action id and option names, never a path (S20). Python checks everything again and
   * runs Windows' own fixed commands (admin prompt for most). Nothing here can be stopped. */
  const HIDDEN_STILL = 'Still running — this can take a while. It can\'t be stopped.';
  let hiddenBox = null, hrTimer = null, hrBusy = false;

  function hiddenSection() {
    if (!hiddenBox) hiddenBox = h('section', { class: 'tc-section hid-section', id: 'hidden-files', 'aria-labelledby': 'h-hid' });
    const H = state.hidden;
    if (!H.loaded) { H.loaded = true; loadHidden(false); resumeHidden(); }
    renderHidden();
    return hiddenBox;
  }

  async function resumeHidden() {
    const p = await callRaw('hidden_progress');
    if (p && !p.error && p.running && !hrTimer) { state.hidden.job = p; renderHidden(); watchHidden(); }
  }

  async function loadHidden(refresh) {
    const H = state.hidden;
    if (H.loading) return;
    H.loading = true;
    renderHidden();
    const r = await call('hidden_list', !!refresh);
    H.loading = false;
    if (r) H.data = r;
    renderHidden();
  }

  function revealHidden() {
    setTimeout(() => {
      const el = hiddenBox && document.contains(hiddenBox) ? hiddenBox : null;
      if (el) el.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }, 30);
  }

  function renderHidden() {
    if (!hiddenBox) return;
    const H = state.hidden;
    const D = H.data;
    const job = H.job && H.job.running ? H.job : null;
    const pf = (D && D.preflight) || {};
    clear(hiddenBox,
      h('div', { class: 'tc-head' },
        h('h2', { id: 'h-hid', text: 'Big hidden files' }),
        h('span', { class: 'muted small', text: 'Files Windows keeps for itself. Linis only uses Windows\' own commands, after your yes.' })),
      h('div', { class: 'card tc-card', id: 'hidden-card' },
        h('div', { class: 'row' },
          h('div', { class: 'muted small' }, D && D.total ? [h('b', { class: 'num', style: { color: 'var(--text)' }, text: size(D.total) }), ' Linis can help with (the page file is only explained)'] : ''),
          h('div', { class: 'toolbar' },
            h('button', { class: 'btn ghost small', type: 'button', disabled: H.loading || !!job, onclick: () => loadHidden(true) }, 'Measure again'))),
        pf.block ? h('div', { class: 'note red', style: { marginTop: '10px' }, role: 'alert' }, h('strong', { text: 'On battery. ' }), pf.block)
          : pf.warning ? h('div', { class: 'note amber', style: { marginTop: '10px' } }, pf.warning) : null,
        h('div', { id: 'hidden-progress', 'aria-live': 'polite' }, hiddenProgressKids()),
        H.last ? hiddenResultBox(H.last) : null,
        !D ? (H.loading ? spinnerLine('Looking at Windows\' big hidden files…') : h('div', { class: 'note', style: { marginTop: '10px' }, text: 'Couldn\'t read the big hidden files.' }))
          : h('ul', { class: 'hid-list' }, (D.items || []).map(r => hiddenRow(r, job, pf)))));
  }

  function hiddenProgressKids() {
    const j = state.hidden.job;
    if (!j || !j.running) return [];
    return h('div', { class: 'hid-progress', role: 'status' },
      h('div', { class: 'row' },
        h('span', { class: 'cache-busy' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }),
          h('b', { text: j.label || 'Working' }), h('span', { class: 'muted', text: j.phase ? ` · ${j.phase}` : '' })),
        h('span', { class: 'num muted', text: duration(j.elapsed || 0) })),
      j.command ? h('code', { class: 'hid-cmd', text: j.command }) : null,
      h('div', { class: 'muted small', text: j.still_running ? HIDDEN_STILL : (j.action === 'compact_vhdx' ? 'Don\'t start Docker/WSL until this finishes.' : 'Linis keeps checking until Windows is done.') }));
  }

  function updateHiddenProgress() {
    const el = hiddenBox && $('#hidden-progress', hiddenBox);
    if (el) clear(el, hiddenProgressKids());
  }

  function hiddenResultBox(r) {
    const freed = r.freed ? ` Freed ${size(r.freed)}.` : '';
    const msg = r.message || (r.ok ? 'Done.' : 'It didn\'t work.');
    const free = r.free_after && !/C: now/.test(msg) ? ` C: now ${size(r.free_after)} free.` : '';
    return h('div', { class: `note ${r.ok ? 'green' : r.skipped ? '' : 'amber'} hid-result`, role: 'status' },
      h('div', { class: 'row' },
        h('div', { text: msg + (r.freed && !/Freed/.test(msg) ? freed : '') + free }),
        h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Dismiss', html: ICON.close, onclick: () => { state.hidden.last = null; renderHidden(); } })),
      r.output_tail ? h('details', { class: 'hid-output' }, h('summary', { text: 'Show output' }), h('pre', { text: r.output_tail })) : null);
  }

  function hiddenRow(r, job, pf) {
    const mine = !!(job && job.key === r.key);
    const acts = r.actions || [];
    const buttons = acts.map(a => {
      const blockedBy = a.blocked || (a.id === 'compact_vhdx' && r.in_use) || (a.admin && pf.block) || null;
      return h('div', { class: 'hid-act' },
        h('button', { class: 'btn small', type: 'button', disabled: !!job || !!blockedBy, title: blockedBy || null,
          'data-hidden-action': `${r.key}|${a.id}`, onclick: () => hiddenFlow(r.key, a.id) }, a.label + (a.admin || a.id === 'wsl_shutdown' ? '…' : '')),
        a.blocked ? h('span', { class: 'muted small hid-why', text: a.blocked }) : null);
    });
    return h('li', { class: 'hid-row' + (r.in_use ? ' inuse' : '') + (mine ? ' busy' : '') },
      h('div', { class: 'cache-main' },
        h('div', {}, h('b', { text: r.name }), r.note ? h('span', { class: 'muted small', text: '  ' + r.note }) : null),
        h('div', { class: 'small', text: r.what }),
        r.tradeoff ? h('div', { class: 'muted small', text: r.tradeoff }) : null,
        r.in_use ? h('div', { class: 'hid-inuse small' }, h('span', { text: 'In use: ' }), r.in_use) : null,
        r.path ? h('div', { class: 'path', text: r.path }) : null),
      h('div', { class: 'hid-size' },
        r.size === null || r.size === undefined
          ? [h('span', { class: 'num cache-size', text: '?' }), h('span', { class: 'muted small', text: 'unknown without admin' })]
          : h('span', { class: 'num cache-size', text: size(r.size) })),
      h('div', { class: 'hid-acts' }, mine ? h('span', { class: 'cache-busy' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), 'Running…')
        : acts.length ? buttons : h('span', { class: 'muted small', text: r.key === 'pagefile' ? 'Explained only' : '—' })));
  }

  async function hiddenFlow(key, actionId, preset) {
    const H = state.hidden;
    if (!H.data) await loadHidden(false);
    const row = ((H.data && H.data.items) || []).find(x => x.key === key);
    const a = row && (row.actions || []).find(x => x.id === actionId);
    if (!row || !a) { toast(row ? `That isn't possible for ${row.name} right now.` : 'Linis didn\'t find that item.', 'warn'); return; }
    if (H.job && H.job.running) { toast('Another Windows change is still running. Wait for it to finish.', 'warn'); return; }
    if (a.blocked) { toast(a.blocked, 'warn'); return; }
    const pf = (H.data && H.data.preflight) || {};
    const opts = {};
    const optBoxes = Object.entries(a.options || {}).map(([k, label]) => {
      opts[k] = !!(preset && preset[k]);
      return h('label', { class: 'cache-opt' }, h('input', { type: 'checkbox', checked: opts[k], onchange: e => { opts[k] = e.target.checked; } }), h('span', { text: label }));
    });
    const opener = !a.admin && a.id !== 'wsl_shutdown';
    const extra = h('div', { class: 'hid-confirm' },
      h('div', { class: 'sub-h', style: { marginTop: 0 }, text: opener ? 'Linis opens' : 'Linis runs' }),
      h('div', { class: 'cmd-list' }, h('code', { text: a.command })),
      optBoxes.length ? h('div', { class: 'hid-opts' }, optBoxes) : null,
      a.id === 'wsl_shutdown' ? h('p', { text: 'Running Linux programs stop (Docker Desktop too).' }) : null,
      !opener && row.tradeoff && a.id !== 'wsl_shutdown' ? h('p', {}, h('b', { text: 'What you give up: ' }), row.tradeoff) : null,
      a.undo ? h('p', {}, h('b', { text: 'Undo: ' }), a.undo) : null,
      a.admin ? h('p', { text: a.frees_estimate ? `Frees about ${size(a.frees_estimate)}.` : 'Linis shows the real space freed afterwards.' }) : null,
      a.needs_free ? h('p', { text: `Needs about ${size(a.needs_free)} free on ${driveName()}.` }) : null,
      a.id === 'compact_vhdx' && !/Don't start Docker\/WSL/.test(row.tradeoff || '') ? h('p', { text: 'Don\'t start Docker/WSL until this finishes.' }) : null,
      a.admin && pf.warning ? h('div', { class: 'note amber', text: pf.warning }) : null,
      a.admin ? h('div', { class: 'note red' }, h('strong', { text: 'Can\'t be stopped once started. ' }), 'Windows will ask for admin permission.') : null);
    const ok = await confirmDialog({ title: `${a.label} — ${row.name}`, ok: a.label, danger: !!a.admin, extra });
    if (!ok) return;
    const chosen = {};
    for (const [k, v] of Object.entries(opts)) if (v) chosen[k] = true;
    const r = await call('hidden_run', key, actionId, chosen);
    if (!r) { loadHidden(true); return; }
    H.job = { running: true, key, action: actionId, label: a.label, command: r.command, phase: a.admin ? 'waiting for Windows\' admin prompt' : 'starting', elapsed: 0 };
    H.last = null;
    renderHidden();
    watchHidden();
  }

  function watchHidden() {
    if (!hrTimer) hrTimer = setInterval(pollHidden, 700);
    pollHidden();
  }

  async function pollHidden() {
    if (hrBusy) return;
    hrBusy = true;
    const p = await callRaw('hidden_progress');
    hrBusy = false;
    if (!p || p.error) return;
    const H = state.hidden;
    if (p.running) { H.job = p; updateHiddenProgress(); return; }
    clearInterval(hrTimer);
    hrTimer = null;
    H.job = null;
    if (p.error) toast(String(p.error), 'error', 9000);
    const r = p.result;
    if (r) {
      H.last = r;
      const msg = r.message || (r.ok ? 'Done.' : 'It didn\'t work.');
      const extra = (r.freed && !/Freed/.test(msg) ? ` Freed ${size(r.freed)}.` : '') + (r.free_after && !/C: now/.test(msg) ? ` C: now ${size(r.free_after)} free.` : '');
      toast(msg + extra, r.ok ? 'ok' : r.skipped ? 'info' : 'warn', 9000);
    }
    state.overview = null;
    refreshBadges();
    await loadHidden(true);
  }

  /** From the assistant: open the confirm for one item/action, with its options pre-ticked. */
  async function pendingSystemAction(o) {
    go('clean', { section: 'hidden' });
    if (!state.hidden.data) await loadHidden(false);
    revealHidden();
    if (!o.key || !o.action) return;
    hiddenFlow(String(o.key), String(o.action), o.options || {});
  }

  // ================================================================== SCREENSHOTS
  /* Linis only suggests here. Receipts, school, IDs and anything personal are never
   * suggested (Python decides). Ticking uses mark/unmark like the Clean page; cleaning
   * is the normal Clean -> Recycle Bin -> Undo flow. OCR text never reaches this page. */
  const TAG_LABEL = {
    code: 'Code', error: 'Errors', chat: 'Chats', receipt: 'Receipts', school: 'School', id_document: 'IDs',
    meme: 'Memes', game: 'Games', social: 'Social', shopping: 'Shopping', map: 'Maps', document: 'Documents',
    blank: 'Blank', other: 'Other',
  };
  const TAG_ONE = {
    code: 'code', error: 'error', chat: 'chat', receipt: 'receipt', school: 'school', id_document: 'ID',
    meme: 'meme', game: 'game', social: 'social', shopping: 'shopping', map: 'map', document: 'document',
    blank: 'blank', other: 'other',
  };
  const CONF_LABEL = { high: 'Proven', medium: 'Likely', low: 'Maybe' };
  const PULL_CMD = 'ollama pull qwen2.5vl:3b';
  const shotIcon = SVG('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 15l5-4 4 3 3-2 6 4"/><circle cx="15.5" cy="9.5" r="1.5"/>');

  async function loadScreens(params = {}) {
    const root = $('#page-screens');
    const S = state.screens;
    if (!S.status) clear(root, screensHead(), spinnerLine('Looking for new screenshots…'));
    await autoScreens();                                   // new ones show up without a scan
    const st = await call('screens_status');
    if (!st) {
      if (!S.status) clear(root, screensHead(), h('div', { class: 'empty', text: 'Couldn\'t load the screenshots.' }),
        h('div', { style: { textAlign: 'center' } }, h('button', { class: 'btn', type: 'button', onclick: () => loadScreens() }, 'Try again')));
      return;
    }
    S.status = st;
    if (st.running && !scTimer) watchScreens(false);
    const list = await call('screens_list', S.tag, S.q);
    if (list) S.list = list;
    else if (S.tag || S.q) { S.tag = null; S.q = ''; }
    if (state.page !== 'screens') return;
    renderScreens(params);
  }

  function screensHead() {
    return pageHead('h-screens', 'Screenshots',
      'Read on this laptop only. Linis only suggests: receipts, school, IDs and anything personal are never suggested.');
  }

  function renderScreens(params = {}) {
    const root = $('#page-screens');
    const S = state.screens;
    const st = S.status;

    // ---- numbers
    const analyzed = Number(st.analyzed || 0), total = Number(st.total || 0);
    const showTag = key => { S.tag = S.tag === key ? null : key; refreshShotList(); };
    const stats = h('div', { class: 'stats' },
      statCard('shot', 'Analyzed', analyzed.toLocaleString(), `of ${plural(total, 'screenshot')}${st.pending ? ` · ${st.pending} waiting` : ''}`,
        meter(analyzed, total || 1)),
      statCard('broom', 'Suggested to clean', String(Number(st.suggested || 0)),
        st.suggested_bytes ? `${size(st.suggested_bytes)} · memes, blanks and exact copies` : 'Memes, blanks and exact copies', null,
        h('button', { class: 'btn', type: 'button', disabled: !st.suggested, onclick: () => showTag('suggested') }, 'Show them')),
      statCard('check', 'Kept', String(Number(st.kept || 0)), 'Receipts, school, IDs and personal ones: never suggested', null,
        h('button', { class: 'btn', type: 'button', disabled: !st.kept, onclick: () => showTag('kept') }, 'Show them')));

    // ---- analyzer bar
    const model = st.vision_model
      ? h('span', {}, 'Pictures described by ', h('b', { text: st.vision_model }), ' on this laptop')
      : h('span', {}, 'Text only. For pictures, install a vision model: ', h('code', { text: PULL_CMD }));
    const statusCard = h('div', { class: 'card shots-status' },
      h('div', { class: 'infobar-row' },
        h('span', { class: 'tile small', 'aria-hidden': 'true', html: ICON.shot }),
        h('div', { class: 'shots-model' },
          h('div', { class: 'infobar-label', text: 'Screenshot Analyzer' }),
          h('div', { class: 'muted small' }, model),
          st.ocr === false ? h('div', { class: 'warn small', text: 'Windows text recognition isn\'t available, so text can\'t be read.' }) : null),
        h('div', { class: 'toolbar' },
          h('button', { class: 'btn primary', type: 'button', 'data-screens-btn': '', onclick: () => startScreens(false) }, 'Analyze new screenshots'),
          h('button', { class: 'btn', type: 'button', 'data-screens-btn': '', onclick: () => startScreens(true),
            title: 'Read the text only, without the vision model (faster)' }, 'Text only'),
          h('button', { class: 'btn ghost', type: 'button', 'data-screens-btn': 'forget', disabled: !st.analyzed, onclick: forgetScreens }, 'Forget analysis…'))),
      autoSwitch(st),
      h('div', { class: 'shots-progress', 'data-screens-progress': '', 'aria-live': 'polite' }));

    // ---- filters
    const byTag = st.by_tag || {};
    const chip = (key, label, n) => h('button', {
      class: 'chip' + (key === 'suggested' ? ' medium' : key === 'kept' ? ' high' : ''), type: 'button',
      'aria-pressed': String((S.tag || null) === key),
      onclick: () => { S.tag = (S.tag === key || key === null) ? null : key; refreshShotList(); },
    }, label, n === undefined ? null : h('span', { class: 'chip-n', text: String(n) }));
    const chips = h('div', { class: 'chips', role: 'group', 'aria-label': 'Show screenshots' },
      chip(null, 'All', st.analyzed || 0),
      chip('suggested', 'Suggested', st.suggested || 0),
      chip('kept', 'Kept', st.kept || 0),
      Object.entries(byTag).map(([t, n]) => chip(t, TAG_LABEL[t] || t, n)));

    const search = h('input', {
      type: 'search', class: 'search', placeholder: 'Search text and captions', value: S.q,
      'aria-label': 'Search screenshots by their text or caption', id: 'shots-search',
    });
    let deb = null;
    search.addEventListener('input', () => {
      clearTimeout(deb);
      deb = setTimeout(() => { S.q = search.value.trim(); refreshShotList(); }, 320);
    });
    search.addEventListener('keydown', e => {
      if (e.key === 'Enter') { clearTimeout(deb); S.q = search.value.trim(); refreshShotList(); }
    });

    const count = h('span', { class: 'muted small', id: 'shots-count', 'aria-live': 'polite' });
    const grid = h('div', { class: 'shots', id: 'shots-grid' });
    const foot = h('div', { class: 'shots-foot', id: 'shots-foot' });

    clear(root, screensHead(), stats, statusCard,
      h('div', { class: 'toolbar shots-filters' }, search, count, h('div', { class: 'toolbar', id: 'shots-tools' })),
      h('div', { style: { margin: '10px 0 14px' } }, chips),
      grid, foot);
    fillShots();
    updateScreensProgress();
    if (params.focusSearch) { search.focus(); search.setSelectionRange(search.value.length, search.value.length); }
  }

  /** "Analyze new screenshots automatically": on unless turned off; the tray icon follows it too. */
  function autoSwitch(st) {
    const on = st.auto !== false;
    const input = h('input', { type: 'checkbox', id: 'shots-auto', role: 'switch', checked: on, 'aria-checked': String(on) });
    input.onchange = async () => {
      input.disabled = true;
      const r = await call('ui_prefs_set', { screens_auto: input.checked });
      input.disabled = false;
      if (!r) { input.checked = !input.checked; return; }
      input.setAttribute('aria-checked', String(input.checked));
      state.screens.status.auto = input.checked;
      if (input.checked) { state.screens.autoAt = 0; autoScreens(); }
      toast(input.checked ? 'New screenshots will be found and analyzed by themselves. Nothing is deleted or ticked.'
        : 'New screenshots still show up, but wait for "Analyze new screenshots".', 'ok', 6000);
    };
    return h('label', { class: 'switch-row shots-auto', for: 'shots-auto' },
      h('span', {}, h('b', { text: 'Analyze new screenshots automatically' }),
        h('span', { class: 'sub', style: { display: 'block' }, text: 'Linis checks Pictures\\Screenshots when it opens (and from the tray icon, if it starts with Windows). It only reads and suggests.' })),
      h('span', { class: 'switch' }, input, h('span', { class: 'knob', 'aria-hidden': 'true' })));
  }

  /** Re-fetch only the list (chips / search) and keep the rest of the page. */
  async function refreshShotList() {
    const S = state.screens;
    const focusSearch = document.activeElement && document.activeElement.id === 'shots-search';
    const r = await call('screens_list', S.tag, S.q);
    if (!r || state.page !== 'screens') return;
    S.list = r;
    renderScreens({ focusSearch });
  }

  function fillShots() {
    const S = state.screens;
    const st = S.status || {};
    const items = (S.list && S.list.items) || [];
    const grid = $('#shots-grid');
    const count = $('#shots-count');
    if (!grid) return;
    if (S.sel) { const here = new Set(items.map(i => i.id)); [...S.sel].forEach(id => { if (!here.has(id)) S.sel.delete(id); }); }
    count.textContent = (S.q || S.tag) ? `${plural(items.length, 'screenshot')} shown` : '';
    if (!items.length) {
      let msg;
      if (S.q) msg = `No screenshot matches “${S.q}”.`;
      else if (S.tag) msg = 'Nothing here.';
      else if (!st.total) msg = 'No screenshots in Pictures\\Screenshots yet. New ones show up here by themselves.';
      else if (st.running || (S.progress && S.progress.running)) msg = `Reading ${plural(st.total, 'screenshot')}… They show up here as they're done.`;
      else msg = `${plural(st.total, 'screenshot')} waiting. Press “Analyze new screenshots” to read them. Nothing is changed.`;
      clear(grid, h('div', { class: 'empty shots-empty', text: msg }));
    } else {
      clear(grid, items.map(shotCard));
    }
    shotTools();
    updateShotsFoot();
  }

  /** Select / Select all / Clear / Cancel. Checkboxes exist only while select mode is on. */
  function shotTools() {
    const S = state.screens, box = $('#shots-tools');
    if (!box) return;
    const items = (S.list && S.list.items) || [];
    if (!S.sel) {
      clear(box, h('button', { class: 'btn', type: 'button', disabled: !items.length,
        title: 'Tick screenshots, then delete them together', onclick: () => { S.sel = new Set(); fillShots(); } }, 'Select'));
      return;
    }
    clear(box,
      h('button', { class: 'btn', type: 'button', disabled: !items.length, onclick: () => { items.forEach(i => S.sel.add(i.id)); fillShots(); } }, 'Select all shown'),
      h('button', { class: 'btn ghost', type: 'button', disabled: !S.sel.size, onclick: () => { S.sel.clear(); fillShots(); } }, 'Clear'),
      h('button', { class: 'btn ghost', type: 'button', onclick: () => { S.sel = null; fillShots(); } }, 'Cancel'));
  }

  function toggleShot(it, card, on) {
    const S = state.screens;
    if (!S.sel) return;
    const now = on === undefined ? !S.sel.has(it.id) : !!on;
    if (now) S.sel.add(it.id); else S.sel.delete(it.id);
    card.classList.toggle('selected', now);
    const box = card.querySelector('.shot-sel');
    if (box) box.checked = now;
    shotTools();
    updateShotsFoot();
  }

  function shotThumb(it, cls = '') {
    return it.thumb
      ? h('img', { src: it.thumb, alt: it.name, loading: 'lazy', decoding: 'async', class: cls })
      : h('span', { class: 'shot-ph ' + cls, role: 'img', 'aria-label': it.name, html: shotIcon });
  }

  function tagPills(tags) {
    return h('div', { class: 'pills' }, (tags || []).map(t => h('span', { class: 'pill' + (t === 'blank' ? ' dim' : ''), text: TAG_ONE[t] || t })));
  }

  function shotWhy(it) {
    if (it.kept_reason) return h('div', { class: 'shot-note kept' }, h('b', { text: 'Kept: ' }), it.kept_reason);
    const s = it.suggestion;
    if (!s) return null;
    return h('div', { class: 'shot-note' },
      h('span', { class: `badge ${s.confidence}`, text: CONF_LABEL[s.confidence] || s.confidence }), ' ',
      h('span', { text: (s.reasons || []).join('; ') }));
  }

  function shotTick(it) {
    if (!it.suggestion || it.kept_reason) return null;
    const on = !!(it.marked && it.checked);
    const box = h('input', { type: 'checkbox', checked: on, 'aria-label': `Tick ${it.name} to clean` });
    box.addEventListener('click', e => e.stopPropagation());
    box.addEventListener('change', async () => {
      box.disabled = true;
      await tickShot(it, box.checked);
      box.checked = !!(it.marked && it.checked);
      box.disabled = false;
      const card = box.closest('.shot');
      if (card) card.classList.toggle('ticked', box.checked);
    });
    return h('label', { class: 'shot-tick', onclick: e => e.stopPropagation() }, box, h('span', { text: on ? 'Ticked' : 'Tick to clean' }));
  }

  function shotCard(it) {
    const S = state.screens;
    const on = !!(it.marked && it.checked);
    const picked = !!(S.sel && S.sel.has(it.id));
    const open = () => (S.sel ? toggleShot(it, card) : openShotDetail(it));
    const card = h('div', { class: 'shot' + (on ? ' ticked' : '') + (S.sel ? ' selectable' : '') + (picked ? ' selected' : '') + (it.kept_reason ? ' kept' : it.suggestion ? ' suggested' : ''), 'data-id': it.id },
      S.sel ? h('input', { type: 'checkbox', class: 'shot-sel', checked: picked, 'aria-label': `Select ${it.name}`,
        onclick: e => e.stopPropagation(), onchange: e => toggleShot(it, card, e.target.checked) }) : null,
      h('button', { class: 'shot-thumb', type: 'button', 'aria-label': S.sel ? `Select ${it.name}` : `Details for ${it.name}`, onclick: (e) => { e.stopPropagation(); open(); } },
        shotThumb(it)),
      h('div', { class: 'shot-body' },
        h('div', { class: 'shot-name', title: it.name, text: it.name }),
        h('div', { class: 'shot-meta' }, h('span', { class: 'num', text: size(it.size) }), it.mtime ? h('span', { text: ' · ' + ago(it.mtime), title: dateText(it.mtime) }) : null),
        it.caption ? h('div', { class: 'shot-cap', text: it.caption }) : null,
        tagPills(it.tags),
        shotWhy(it),
        S.sel ? null : shotTick(it)));
    card.addEventListener('click', open);
    return card;
  }

  async function tickShot(it, on) {
    const S = state.screens;
    const was = !!(it.marked && it.checked);
    if (on) {
      if (it.marked && !it.checked) {
        if (await call('set_checked', it.id, true)) it.checked = true;
      } else {
        const r = await call('mark', [it.id]);
        if (r) {
          const got = await handleMarkResult(r);
          if (got.has(it.id)) { it.marked = true; it.checked = true; }
        }
      }
    } else if (await call('unmark', [it.id])) {
      it.marked = false; it.checked = false;
    }
    const now = !!(it.marked && it.checked);
    if (now !== was && S.list) {
      const t = S.list.ticked || (S.list.ticked = { count: 0, bytes: 0 });
      t.count = Math.max(0, t.count + (now ? 1 : -1));
      t.bytes = Math.max(0, t.bytes + (now ? 1 : -1) * (it.size || 0));
    }
    const lab = $(`.shot[data-id="${it.id}"] .shot-tick span`);
    if (lab) lab.textContent = now ? 'Ticked' : 'Tick to clean';
    updateShotsFoot();
    state.clean.items = null;
    refreshBadges();
  }

  function updateShotsFoot() {
    const foot = $('#shots-foot');
    if (!foot) return;
    const S = state.screens;
    if (S.sel) {
      const items = (S.list && S.list.items) || [];
      const ids = items.filter(i => S.sel.has(i.id)).map(i => i.id);
      const bytes = sum(items.filter(i => S.sel.has(i.id)));
      clear(foot,
        h('span', {}, h('b', { text: plural(ids.length, 'screenshot') }), h('span', { class: 'muted', text: ` selected${ids.length ? ` · ${size(bytes)}` : ''}` })),
        h('button', { class: 'btn danger', type: 'button', disabled: !ids.length, onclick: () => deleteShots(ids) }, 'Delete selected…'),
        h('span', { class: 'muted small', text: 'They go to the Recycle Bin. Undo brings them back.' }));
      return;
    }
    const t = (S.list && S.list.ticked) || { count: 0, bytes: 0 };
    clear(foot,
      h('span', {}, h('b', { text: plural(t.count, 'screenshot') }), h('span', { class: 'muted', text: ` ticked${t.count ? ` · ${size(t.bytes)}` : ''}` })),
      h('button', { class: 'btn small' + (t.count ? ' primary' : ''), type: 'button', onclick: () => go('clean') }, 'Go to Clean →'),
      h('span', { class: 'muted small', text: 'Nothing moves until you press Clean. Undo brings it back.' }));
  }

  function openShotDetail(it) {
    const el = $('#app-drawer');
    const closeBtn = h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Close details', html: ICON.close, onclick: () => drawer.close() });
    const s = it.suggestion;
    const body = h('div', { class: 'drawer-body' },
      h('div', { class: 'shot-big' }, shotThumb(it)),
      it.kept_reason ? h('div', { class: 'note green', style: { marginBottom: '14px' } }, h('strong', { text: 'Kept. ' }), it.kept_reason + '. Linis never suggests it.')
        : s ? h('div', { class: 'note amber', style: { marginBottom: '14px' } },
          h('span', { class: `badge ${s.confidence}`, text: CONF_LABEL[s.confidence] || s.confidence }), ' ',
          (s.reasons || []).join('; '),
          s.keeper_name ? h('div', { class: 'small', style: { marginTop: '4px' }, text: `The copy that stays: ${s.keeper_name}` }) : null)
          : h('div', { class: 'note', style: { marginBottom: '14px' }, text: 'Not suggested. Linis leaves it alone.' }),
      h('dl', { class: 'kv' },
        h('dt', { text: 'Caption' }), h('dd', { text: it.caption || '—' }),
        h('dt', { text: 'Tags' }), h('dd', {}, tagPills(it.tags)),
        h('dt', { text: 'Size' }), h('dd', { text: size(it.size) }),
        it.width ? [h('dt', { text: 'Picture' }), h('dd', { text: `${it.width} × ${it.height} px` })] : null,
        h('dt', { text: 'Taken' }), h('dd', { text: dateText(it.mtime) || '—' }),
        it.folder ? [h('dt', { text: 'Folder' }), h('dd', { class: 'path', text: it.folder })] : null));
    const foot = h('div', { class: 'drawer-foot' },
      it.folder ? h('button', { class: 'btn', type: 'button', onclick: () => call('open_target', it.folder) },
        h('span', { html: ICON.open, style: { display: 'inline-flex' } }), 'Open folder') : null,
      h('button', { class: 'btn danger', type: 'button', onclick: () => { drawer.close(); deleteShots([it.id]); } }, 'Delete…'),
      h('button', { class: 'btn ghost', type: 'button', onclick: () => drawer.close() }, 'Close'));
    clear(el, h('div', { class: 'drawer-head' }, h('h2', { id: 'drawer-title', text: it.name }), closeBtn), body, foot);
    drawer.open();
    closeBtn.focus();
  }

  /** Move these screenshots (ids only, never paths) to the Recycle Bin after a look at the list. */
  async function deleteShots(ids) {
    if (!ids.length) return;
    const m = openModal({ title: ids.length === 1 ? 'Delete this screenshot?' : `Delete ${ids.length} screenshots?`, wide: true });
    m.set(spinnerLine('Checking them again…'));
    m.buttons([{ label: 'Cancel', onClick: () => m.close() }]);
    const p = await call('screens_delete_preview', ids);
    if (!p) { m.close(); return; }
    const items = p.items || [];
    const go_ = items.filter(i => !i.reason), skip = items.filter(i => i.reason);
    if (!go_.length) {
      m.set(h('p', { text: 'None of these can be moved right now:' }),
        h('div', { class: 'scroll' }, pathList(skip, { reasonKey: 'reason' })));
      m.buttons([{ label: 'Close', kind: 'primary', onClick: () => m.close() }]);
      return;
    }
    m.set(
      h('p', { text: 'These will be moved to the Recycle Bin. You can bring them back with Undo.' }),
      h('div', { class: 'scroll' }, pathList(go_)),
      h('div', { class: 'total-line' }, h('span', { text: 'Total' }), h('span', { text: size(p.total) })),
      skip.length ? [h('div', { class: 'sub-h', text: `Skipped — ${plural(skip.length, 'file')}` }), h('div', { class: 'scroll' }, pathList(skip, { reasonKey: 'reason' }))] : null,
      p.big_batch ? h('div', { class: 'note amber', style: { marginTop: '12px' } }, h('strong', { text: 'This is a big batch. ' }), 'Take a moment to look through the list before you go on.') : null);
    m.buttons([
      { label: 'Cancel', onClick: () => m.close() },
      {
        label: `Move ${plural(go_.length, 'file')} (${size(p.total)}) to the Recycle Bin`, kind: 'primary', onClick: async () => {
          m.set(h('div', { class: 'wait', role: 'status' }, h('span', { class: 'spinner big', 'aria-hidden': 'true' }), h('b', { text: 'Moving to the Recycle Bin…' })));
          m.buttons([]);
          m.setBusy(true);
          const r = await callRaw('screens_delete', go_.map(i => i.id), true);
          m.setBusy(false);
          m.close();
          if (!r || (r.error && !r.batch_id)) toast(String(r && r.error || 'Deleting failed. Nothing was moved.'), 'error');
          else {
            toast(`Moved ${plural(r.recycled || 0, 'screenshot')} (${size(r.bytes)}) to the Recycle Bin. Undo can bring them back.` +
              ((r.skipped || []).length ? `\n${r.skipped.length} skipped.` : ''), 'ok', 8000);
            if (r.error) toast(String(r.error), 'warn', 9000);
          }
          state.screens.sel = null;
          state.clean.items = null;
          afterClean();
          if (state.page === 'screens') loadScreens();
        },
      },
    ]);
  }

  /** Find new screenshots in the Screenshots folder (no full scan) and, unless the switch is off,
   *  analyze them in the background. At most every 20 s, so page reloads don't repeat it. */
  async function autoScreens() {
    const S = state.screens;
    if (S.autoAt && Date.now() - S.autoAt < 20000) return null;
    S.autoAt = Date.now();
    const r = await callRaw('screens_auto');
    if (!r || r.error) return null;
    if (r.started) {
      S.progress = { running: true, i: 0, n: 0, current_name: '', done: false };
      watchScreens(false);
    }
    return r;
  }

  async function startScreens(textOnly) {
    const r = await call('screens_start', !!textOnly);
    if (!r) return;
    state.screens.progress = { running: true, i: 0, n: 0, current_name: '', done: false };
    watchScreens(true);
  }

  // ---- progress polling (the analysis runs on its own Python thread)
  let scTimer = null, scBusy = false;
  function watchScreens(announce) {
    state.screens.watching = true;
    if (announce) toast(state.screens.progress && state.screens.progress.text_only ? 'Reading the text of your screenshots…' : 'Analyzing your screenshots… You can keep using Linis.', 'info', 3500);
    updateScreensProgress();
    if (!scTimer) scTimer = setInterval(pollScreens, 700);
    pollScreens();
  }

  async function pollScreens() {
    if (scBusy) return;
    scBusy = true;
    const p = await callRaw('screens_progress');
    scBusy = false;
    if (!p || p.error) return;
    state.screens.progress = p;
    updateScreensProgress();
    if (p.running) return;
    clearInterval(scTimer);
    scTimer = null;
    if (state.screens.watching) {
      state.screens.watching = false;
      if (p.error) toast(String(p.error), 'error');
      else if (p.message) toast(String(p.message), p.cancelled ? 'warn' : 'ok', 8000);
    }
    state.overview = null;
    state.clean.items = null;
    refreshBadges();
    if (state.page === 'screens') loadScreens();
    else if (state.page === 'overview') loadOverview();
  }

  function updateScreensProgress() {
    const p = state.screens.progress;
    const running = !!(p && p.running);
    const nav = $('#nav-screens-busy');
    if (nav) nav.hidden = !running;
    $$('[data-screens-btn]').forEach(b => { b.disabled = running || (b.dataset.screensBtn === 'forget' && !(state.screens.status || {}).analyzed); });
    const box = $('[data-screens-progress]');
    if (!box) return;
    if (!running) { clear(box); box.hidden = true; return; }
    box.hidden = false;
    const pct = p.n ? Math.min(100, (p.i / p.n) * 100) : 0;
    const label = p.n ? `${p.i} of ${p.n}` + (p.current_name ? ` · ${p.current_name}` : '') : 'Looking for new screenshots…';
    let bar = $('.progress', box);
    if (!bar) {
      bar = h('div', { class: 'progress', role: 'progressbar', 'aria-label': 'Screenshot analysis', 'aria-valuemin': '0', 'aria-valuemax': '100' }, h('span'));
      clear(box,
        bar,
        h('div', { class: 'row' },
          h('span', { class: 'progress-text', text: '' }),
          h('button', { class: 'btn small', type: 'button', onclick: cancelScreens }, 'Cancel')));
    }
    bar.setAttribute('aria-valuenow', pct.toFixed(0));
    bar.setAttribute('aria-valuetext', label);
    bar.classList.toggle('indeterminate', !p.n);
    $('span', bar).style.width = (p.n ? pct : 100) + '%';
    $('.progress-text', box).textContent = label;
  }

  async function cancelScreens() {
    const r = await call('screens_cancel');
    if (r && r.running) toast('Stopping after the current screenshot…', 'info', 3000);
  }

  function forgetScreens() {
    const m = openModal({ title: 'Forget the analysis?' });
    let btns;
    const input = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: 'forget', 'aria-label': 'Type forget to confirm' });
    const ok = () => input.value.trim().toLowerCase() === 'forget';
    input.addEventListener('input', () => { btns[1].disabled = !ok(); });
    const doIt = async () => {
      if (!ok()) return;
      m.setBusy(true);
      const r = await call('screens_forget', 'forget');
      m.setBusy(false);
      m.close();
      if (r) toast(`Forgot the analysis of ${plural(r.forgotten || 0, 'screenshot')}. Your screenshots themselves are untouched.`, 'ok');
      state.screens.status = null; state.screens.tag = null; state.screens.q = '';
      state.overview = null; state.clean.items = null;
      refreshBadges();
      if (state.page === 'screens') loadScreens();
    };
    input.addEventListener('keydown', e => { if (e.key === 'Enter') doIt(); });
    m.set(
      h('p', { text: 'Linis erases what it stored about your screenshots: the text it read, the captions, the tags and the small previews.' }),
      h('div', { class: 'note' }, 'Your screenshots stay exactly where they are. Nothing is moved or deleted. You can analyze them again later.'),
      h('label', { class: 'typed' }, h('span', {}, 'Type ', h('b', { text: 'forget' }), ' to confirm'), input));
    btns = m.buttons([
      { label: 'Cancel', onClick: () => m.close() },
      { label: 'Forget analysis', kind: 'danger', disabled: true, onClick: doIt },
    ]);
  }

  // ================================================================== RECYCLE BIN
  async function loadBin(params = {}) {
    if ('filter' in params) state.bin.filter = params.filter || null;
    const root = $('#page-bin');
    clear(root, pageHead('h-bin', 'Recycle Bin'), spinnerLine('Loading…'));
    const r = await call('bin_list');
    if (state.page !== 'bin') return;
    if (!r) { clear(root, pageHead('h-bin', 'Recycle Bin'), h('div', { class: 'empty', text: 'Couldn\'t read the Recycle Bin.' })); return; }
    const all = r.batches || [];
    const flt = state.bin.filter;
    const list = flt ? all.filter(b => String(b.label || '').toLowerCase().includes(flt.toLowerCase())) : all;
    const total = sum(list, 'bytes');
    const items = list.reduce((a, b) => a + (b.items || 0), 0);
    const oldest = list.reduce((a, b) => Math.min(a, b.started_at || Infinity), Infinity);
    /** An icon for a batch: the app's own icon for its leftovers, a broom for cleans, a picture for screenshots. */
    const batchTile = b => {
      const label = String(b.label || '');
      const app = label.match(/^(.+?) (leftovers|cache|files)\b/i);
      if (/^clean\b/i.test(label)) return iconTile(null, { glyph: 'broom' }, { cls: '' });
      if (/screenshot/i.test(label)) return iconTile(null, { glyph: 'shot' }, { cls: '' });
      if (app) return iconTile(null, appLetter(app[1]), { cls: '', kind: 'app', key: app[1] });
      return iconTile(null, { glyph: 'bin' }, { cls: '' });
    };
    clear(root,
      pageHead('h-bin', 'Recycle Bin', 'Things Linis moved here. They still use disk space until they\'re deleted.',
        h('button', { class: 'btn', type: 'button', onclick: () => call('open_target', 'shell:RecycleBinFolder') }, h('span', { html: ICON.open, style: { display: 'inline-flex' } }), 'Open Recycle Bin')),
      h('div', { class: 'stats' },
        statCard('bin', 'Space Linis is holding', size(total), 'Comes back when these are deleted', null),
        statCard('folder', 'Batches', String(list.length), list.length ? `Oldest moved ${ago(oldest)}` : 'Nothing waiting', null),
        statCard('file', 'Items', items.toLocaleString(), 'Files and folders in these batches', null,
          h('button', { class: 'btn', type: 'button', onclick: undoFlow }, 'Undo last clean'))),
      h('div', { class: 'card infobar bin-note' },
        h('span', { class: 'tile small', 'aria-hidden': 'true', html: ICON.lock }),
        h('span', { class: 'infobar-label', text: 'Only Linis\'s own items' }),
        h('span', { class: 'muted small', text: 'Linis never deletes anything else in your Recycle Bin. Deleting here is permanent: you type the word delete first.' })),
      flt ? h('div', { class: 'toolbar', style: { marginBottom: '12px' } },
        h('span', { class: 'chip', style: { color: 'var(--text)' } }, `Showing: ${flt}`),
        h('button', { class: 'btn ghost small', type: 'button', onclick: () => loadBin({ filter: null }) }, 'Show all')) : null,
      list.length ? h('div', { class: 'batch-list' }, list.map(b => h('div', { class: 'card batch' },
        batchTile(b),
        h('div', { class: 'batch-main' }, h('div', { class: 'label', text: b.label || `Batch ${b.id}` }),
          h('div', { class: 'meta', title: dateText(b.started_at) }, `${plural(b.items || 0, 'item')} · moved ${ago(b.started_at)}`)),
        h('span', { class: 'size', text: size(b.bytes) }),
        h('button', { class: 'btn danger small', type: 'button', onclick: () => purgeBatch(b), 'aria-label': `Delete ${b.label || 'batch'} permanently` }, 'Delete permanently…'))))
        : h('div', { class: 'empty', text: flt ? `Nothing from ${flt} is waiting in the Recycle Bin.` : 'No uninstall leftovers or other named batches are in the Recycle Bin. Files moved on the Clean page are listed in its History.' }));
    fillIcons(root);
  }

  async function purgeBatch(b) {
    const word = await typedDeleteDialog({
      title: 'Delete permanently?',
      message: `“${b.label || 'This batch'}” — ${plural(b.items || 0, 'item')}, ${size(b.bytes)}. This frees the space for good.`,
    });
    if (word !== 'delete') return;
    toast('Deleting…', 'info', 2500);
    const r = await call('bin_purge', b.id, word);
    if (r) {
      const f = (r.failed || []).length;
      toast(`Freed ${size(r.bytes_freed)}.` + ((r.missing || []).length ? ` ${r.missing.length} were already gone.` : '') + (f ? ` ${f} couldn't be deleted.` : ''), f ? 'warn' : 'ok');
    }
    state.overview = null;
    refreshBadges();
    if (state.page === 'bin') loadBin({});
  }

  // ================================================================== ASSISTANT
  let chatBuilt = false;
  let chatLogEl = null;
  /** One conversation log shared by the Assistant page and the quick-chat bubble (it moves between them). */
  const getChatLog = () => chatLogEl || (chatLogEl = h('div', { class: 'chat-log', id: 'chat-log', role: 'log', 'aria-live': 'polite', 'aria-label': 'Conversation' }));
  const chatFocus = () => { const t = quickChat.isOpen() ? $('#qc-input') : $('#chat-input'); if (t) t.focus(); };
  const setChatBusy = b => { state.chatBusy = b; $$('.chat-send-btn').forEach(x => { x.disabled = b; }); };
  const CHAT_CHIPS = ['What takes space?', 'Which apps take the most space?', 'What can I clean?', 'Clear temp files'];

  function loadChat() {
    quickChat.close();
    if (!chatBuilt) buildChat();
    const col = $('#page-chat .chat-col'), shared = getChatLog();
    if (col && shared.parentElement !== col) col.insertBefore(shared, col.querySelector('.chat-input'));   // the log may be in the quick-chat bubble
    if (!$('#page-chat').classList.contains('started')) mascot.dock($('#chat-dock'));   // Walis greets in the middle until the chat starts
    callRaw('chat_warm');   // load the model while the question is being typed
    setTimeout(() => $('#chat-input').focus(), 30);
  }

  function buildChat() {
    chatBuilt = true;
    const root = $('#page-chat');
    const log = getChatLog();
    const ta = h('textarea', { id: 'chat-input', rows: '1', placeholder: 'Ask Walis about your storage…', 'aria-label': 'Message to Linis' });
    const sendBtn = h('button', { class: 'send-btn chat-send-btn', type: 'button', 'aria-label': 'Send', id: 'chat-send' }, h('span', { html: ICON.send, style: { display: 'inline-flex' } }));
    const grow = () => { ta.style.height = 'auto'; ta.style.height = Math.min(180, ta.scrollHeight) + 'px'; };
    ta.addEventListener('input', grow);
    ta.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
    });
    sendBtn.addEventListener('click', () => send());
    function send(text) {
      const t = (text ?? ta.value).trim();
      if (!t || state.chatBusy) return;
      ta.value = ''; grow();
      ask(t);
    }
    const chips = h('div', { class: 'chips chat-chips', role: 'group', 'aria-label': 'Suggestions' },
      CHAT_CHIPS.map(c => h('button', { class: 'chip', type: 'button', onclick: () => send(c) }, c)));
    const hero = h('div', { class: 'chat-hero', id: 'chat-hero' },
      h('div', { class: 'mascot-dock chat-dock', id: 'chat-dock' }),
      h('h2', { text: 'Hi, I\'m Walis.' }),
      h('p', { class: 'muted', text: 'Ask me where your space goes, which apps are big, or what\'s safe to clean. I never delete anything on my own: you always confirm first.' }),
      chips);
    clear(root,
      pageHead('h-chat', 'Assistant', 'Runs on this laptop. It can look things up and suggest; every action asks you first.'),
      h('div', { class: 'chat-col' }, hero, log,
        h('div', { class: 'chat-input' }, ta, sendBtn),
        h('div', { class: 'chat-hint', text: 'Enter sends · Shift+Enter for a new line' })));
  }

  function scrollChat() {
    const log = getChatLog();
    log.scrollTop = log.scrollHeight;
  }

  // Start the reply, then show it as it's written.
  async function streamChat(text, thinking) {
    const s = await callRaw('chat_start', text);
    if (!s || s.error) return s;
    let live = null;
    for (;;) {
      await new Promise(done => setTimeout(done, 150));
      const p = await callRaw('chat_progress');
      if (!p || p.error) return p;
      if (!p.running) { if (live) live.remove(); return p.reply; }
      if (p.partial) {
        if (!live) { live = h('div', { class: 'msg bot' }); thinking.before(live); thinking.hidden = true; }
        live.innerHTML = renderMarkdown(p.partial);
        scrollChat();
      }
    }
  }

  async function ask(text) {
    const log = getChatLog();
    if (!$('#page-chat').classList.contains('started')) { $('#page-chat').classList.add('started'); mascot.dock(null); }
    log.appendChild(h('div', { class: 'msg user', text }));
    const thinking = h('div', { class: 'thinking', role: 'status' }, h('span', { class: 'dots', 'aria-hidden': 'true' }, h('span'), h('span'), h('span')), h('span', { text: 'thinking…' }));
    log.appendChild(thinking);
    scrollChat();
    setChatBusy(true);
    const r = await streamChat(text, thinking);
    setChatBusy(false);
    thinking.remove();
    if (!quickChat.isOpen() && state.page !== 'chat') mascot.unread(true);   // the answer waits for you
    if (!r || r.error) {
      log.appendChild(h('div', { class: 'msg bot' }, h('span', { class: 'bad', text: String(r && r.error || 'No answer.') })));
      scrollChat();
      return;
    }
    const msg = h('div', { class: 'msg bot' });
    const textEl = h('div');
    textEl.innerHTML = renderMarkdown(r.text || '');
    msg.appendChild(textEl);
    for (const t of r.tables || []) msg.appendChild(renderChatTable(t));
    const pa = r.pending_action;
    if (pa) msg.appendChild(actionCard(pa));
    else if (r.pending_clean) msg.appendChild(actionCard({ kind: 'clean', summary: 'Review the ticked files and clean' }));
    else if (r.pending_undo) msg.appendChild(actionCard({ kind: 'undo', summary: 'Undo the last clean' }));
    if (r.model) msg.appendChild(h('div', { class: 'meta', text: r.model }));
    log.appendChild(msg);
    scrollChat();
    chatFocus();
    if ((r.overrides || []).length) await handleOverrides(r.overrides);
    if (pa) mascot.flash('point', 6000);   // the card asks; nothing runs until Yes
    else refreshBadges();
  }

  const ACTION_LABEL = {
    remove_app: 'Open removal wizard…', clear_cache: 'Clear cache…', force_remove: 'Review force remove…', open: 'Open…', scan: 'Scan…', quick: 'Tick proven files…',
    clean: 'Review and clean…', undo: 'Undo…', empty_leftovers: 'Go to Recycle Bin',
    screens_analyze: 'Analyze screenshots…', screens_browse: 'Show suggested screenshots',
    temp_clean: 'Review old temp files…', cache_clear: 'Review cache clear…', system_action: 'Review this change…',
  };

  /** Walis says something in the chat (after an answered question). */
  function chatSay(md) {
    const log = getChatLog();
    const msg = h('div', { class: 'msg bot' });
    msg.innerHTML = renderMarkdown(md);
    log.appendChild(msg);
    scrollChat();
    if (!quickChat.isOpen() && state.page !== 'chat') { toast(md.replace(/\*\*/g, ''), 'info', 7000); mascot.unread(true); }
  }

  function removalLine(name, o) {
    if (o.cache) return o.moved ? `Done: cleared **${name}**'s cache. ${size(o.moved)} is in the Recycle Bin if you need it back.`
      : `**${name}**'s cache wasn't cleared. Nothing was changed.`;
    if (o.gone) return `Done: **${name}** was removed.` + (o.moved ? ` ${size(o.moved)} of leftovers are in the Recycle Bin, where you can restore them.` : '');
    if (o.notStarted) return `**${name}**'s uninstaller couldn't start, so it's still installed. Say "force remove ${name}" to remove it without its uninstaller.`;
    if (o.changed) return `**${name}** is still installed: its uninstaller didn't finish. Say "force remove ${name}" to try the other way.`;
    return `**${name}** wasn't removed. Nothing was changed.`;
  }

  /** The card under a reply is a question: Yes runs it, No changes nothing (API.md → Chat). */
  function actionCard(pa) {
    const q = h('div', { class: 'what' });
    const extra = h('div', { class: 'ask-extra' });
    const btns = h('div', { class: 'ask-btns' });
    const card = h('div', { class: 'action-card ask' }, q, extra, btns);
    let answered = false;
    const setQ = md => { q.innerHTML = renderMarkdown(md); };
    const answer = (label, fn) => async () => {
      if (answered) return;
      answered = true;
      card.querySelectorAll('button, input').forEach(b => { b.disabled = true; });
      card.classList.add('answered');
      card.appendChild(h('div', { class: 'ask-said', text: `You chose: ${label}` }));
      await fn();
    };
    const btn = (label, kind, fn, disabled = false) =>
      h('button', { class: `btn small ${kind || ''}`.trim(), type: 'button', disabled, onclick: answer(label, fn) }, label);
    const no = () => btn('No', '', async () => chatSay('OK, nothing was changed.'));
    const flow = (name, preMode, mode, typed) => openRemovalWizard(name, preMode, { mode, typed, onEnd: o => chatSay(removalLine(name, o)) });

    if (['remove_app', 'clear_cache', 'force_remove'].includes(pa.kind) && pa.app) {
      setQ(`Checking **${pa.app}**…`);
      callRaw('app_plan', pa.app).then(plan => {
        if (!plan || plan.error) {      // couldn't look first: fall back to the full wizard
          setQ(pa.summary || `Remove **${pa.app}**?`);
          btns.append(btn('Yes', 'primary', async () => openRemovalWizard(pa.app, pa.kind === 'clear_cache' ? 'cache' : pa.kind === 'force_remove' ? 'force' : undefined)), no());
          return;
        }
        const name = plan.name || pa.app;
        const blocked = plan.hard_block || plan.protected || plan.hint || 'Linis can\'t uninstall this app.';
        if (pa.kind === 'force_remove') {
          setQ(`Force remove **${name}**? It skips ${name}'s own uninstaller. You'll see exactly what moves to the Recycle Bin before anything moves.`);
          btns.append(btn('Yes, show me', 'primary', async () => flow(name, 'force')), no());
          return;
        }
        if (pa.kind === 'clear_cache') {
          if (!(plan.cache_total > 0 && !plan.dev_tool && !plan.hard_block)) {
            setQ(plan.cache_total > 0 ? `I can't clear **${name}**'s cache: ${blocked}` : `**${name}** has no cache to clear right now.`);
            btns.append(btn('OK', '', async () => {}));
            return;
          }
          setQ(`Clear **${name}**'s cache (${size(plan.cache_total)})? It goes to the Recycle Bin, and the app rebuilds it as needed.`);
          btns.append(btn('Yes, clear it', 'primary', async () => flow(name, 'cache', 'cache')), no());
          return;
        }
        if (!canRemove(plan)) {
          setQ(`I can't uninstall **${name}**: ${blocked}`);
          btns.append(btn('OK', '', async () => {}));
          return;
        }
        const work = sum(plan.work), hasWork = (plan.work || []).length > 0;
        setQ(`Uninstall **${name}** (${size(plan.total)})? Its own uninstaller runs; what it leaves behind goes to the Recycle Bin, where you can restore it.`
          + (hasWork ? `\n\nCareful: ${size(work)} of it is your own work.` : '')
          + (plan.dev_tool ? `\n\nIt's a programming tool: your code projects may use it.` : ''));
        const yes = [];
        let tn = null;
        if (plan.dev_tool) {
          tn = typedName(name, ok => { yes.forEach(b => { if (!answered) b.disabled = !ok; }); });
          extra.appendChild(tn.wrap);
        }
        const typed = () => (tn ? tn.value() : '');
        yes.push(btn(hasWork ? 'Yes, remove everything' : 'Yes, uninstall', hasWork || plan.dev_tool ? 'danger' : 'primary',
          async () => flow(name, undefined, 'all', typed()), !!tn));
        if (hasWork) yes.push(btn('Uninstall, keep my work', 'primary', async () => flow(name, undefined, 'keep_work', typed()), !!tn));
        btns.append(...yes, no());
      });
      return card;
    }

    setQ(`${pa.summary || ACTION_LABEL[pa.kind] || pa.kind}. Go ahead?`);
    btns.append(btn('Yes', 'primary', async () => handlePending(pa, true)), no());
    return card;
  }

  /** pending_action: every action asks first (API.md → Chat). */
  async function handlePending(pa, asked = false) {
    switch (pa.kind) {
      case 'remove_app':
        if (pa.app) openRemovalWizard(pa.app);
        break;
      case 'clear_cache':
        if (pa.app) openRemovalWizard(pa.app, 'cache');
        break;
      case 'force_remove':
        if (pa.app) openRemovalWizard(pa.app, 'force');
        break;
      case 'open': {
        if (!pa.target) break;
        const ok = asked || await confirmDialog({ title: 'Open this?', message: pa.summary || 'Linis will open:', detail: pa.target, ok: 'Open' });
        if (ok) await call('open_target', pa.target);
        break;
      }
      case 'scan': {
        const ok = asked || await confirmDialog({ title: 'Scan now?', message: (pa.summary ? pa.summary + ' ' : '') + 'Scanning only reads your folders. It can take a few minutes.', ok: 'Scan' });
        if (ok) runScan();
        break;
      }
      case 'quick': {
        const ok = asked || await confirmDialog({ title: 'Tick the proven files?', message: (pa.summary ? pa.summary + ' ' : '') + 'This only ticks them; nothing is moved until you press Clean.', ok: 'Tick them' });
        if (ok) await doQuick();
        break;
      }
      case 'clean':
        cleanFlow();
        break;
      case 'undo':
        undoFlow();
        break;
      case 'empty_leftovers':
        go('bin', { filter: pa.app || null });
        break;
      case 'screens_analyze': {
        const ok = asked || await confirmDialog({ title: 'Analyze your screenshots?', message: (pa.summary ? pa.summary + ' ' : '') + 'Linis only reads them, on this laptop. It can take a few minutes.', ok: 'Analyze' });
        if (ok) { go('screens'); startScreens(false); }
        break;
      }
      case 'screens_browse':
        state.screens.tag = 'suggested';
        go('screens');
        break;
      case 'temp_clean': {
        // Scan with the options the assistant understood, then show the confirm with
        // everything selected. Nothing is deleted until the user presses the red button.
        const o = pa.options || {};
        const T = state.temp;
        if (o.days !== undefined && o.days !== null && DAY_LABEL[Number(o.days)]) T.days = Number(o.days);
        if (DEST_LABEL[o.destination]) T.dest = o.destination;
        T.open = true;
        T.autoConfirm = true;
        go('clean', { section: 'temp' });
        startTempScan();
        break;
      }
      case 'cache_clear':
        pendingCacheClear(pa.options || {});
        break;
      case 'system_action':
        pendingSystemAction(pa.options || {});
        break;
      default:
        toast(`Linis doesn't know how to do “${pa.kind}” from here.`, 'warn');
    }
  }

  function renderChatTable(t) {
    const cols = t.columns || [];
    const frag = document.createDocumentFragment();
    if (t.title) frag.appendChild(h('div', { class: 'tbl-title', text: t.title }));
    const looksNum = (v) => /^[~\d.,\s]+( ?(B|KB|MB|GB|TB|%|files?))?$/i.test(String(v)) && String(v).trim() !== '';
    frag.appendChild(h('div', { class: 'table-wrap' }, h('table', {},
      cols.length ? h('thead', {}, h('tr', {}, cols.map(c => h('th', { text: c })))) : null,
      h('tbody', {}, (t.rows || []).map(row => h('tr', {},
        (Array.isArray(row) ? row : Object.values(row || {})).map(c => h('td', { class: looksNum(c) ? 'num' : 'wrap', text: c ?? '' }))))))));
    return frag;
  }

  /** Tiny safe markdown: escape first, then **bold**, `code`, "- " lists, line breaks. */
  function renderMarkdown(src) {
    const inline = (s) => s.split(/(`[^`\n]+`)/g).map((part, i) =>
      i % 2 ? `<code>${part.slice(1, -1)}</code>` : part.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')).join('');
    const lines = escapeHTML(src).split(/\r?\n/);
    const out = [];
    let list = null, para = [];
    const flushPara = () => { if (para.length) { out.push(`<div>${para.map(inline).join('<br>')}</div>`); para = []; } };
    const flushList = () => { if (list) { out.push(`<ul>${list.map(x => `<li>${inline(x)}</li>`).join('')}</ul>`); list = null; } };
    for (const line of lines) {
      const m = /^\s*[-*•] +(.*)$/.exec(line);
      if (m) { flushPara(); (list = list || []).push(m[1]); continue; }
      flushList();
      if (line.trim() === '') { flushPara(); if (out.length && out[out.length - 1] !== '<div style="height:8px"></div>') out.push('<div style="height:8px"></div>'); continue; }
      para.push(line);
    }
    flushPara(); flushList();
    while (out.length && out[out.length - 1] === '<div style="height:8px"></div>') out.pop();
    return out.join('');
  }

  // ================================================================== mascot (Walis)
  // Sits in a corner, apart from the nav. Drag it (mouse or touch) or, when it
  // has focus, move it with the arrow keys. Its place is saved through the API
  // as fractions of the window, because the window's own storage is wiped on close.
  const mascot = (() => {
    const POSES = ['sit', 'wave', 'listen', 'think', 'point', 'vacuum', 'search', 'done', 'caution', 'oops', 'sleep'];
    const MARGIN = 8, STEP = 16, DRAG_MIN = 4;
    let el = null, img = null, pos = null;   // pos: {x, y} as fractions of the free space; null = default corner

    const room = () => ({ w: Math.max(0, innerWidth - el.offsetWidth - 2 * MARGIN), h: Math.max(0, innerHeight - el.offsetHeight - 2 * MARGIN) });
    const clamp01 = v => Math.min(1, Math.max(0, v));

    /** Sit inside `slot` (the Overview's drive card, the Assistant's welcome), or float again when slot is null. */
    function dock(slot) {
      if (!el) return;
      el.classList.toggle('docked', !!slot);
      if (slot) { el.style.left = el.style.top = el.style.bottom = ''; slot.appendChild(el); face(); return; }
      if (el.parentElement !== document.body) document.body.insertBefore(el, $('#drawer-backdrop'));
      place();
      face();
    }

    /** Walis looks toward the page: mirrored when he sits in the right half of the window. */
    function face() {
      if (!el) return;
      const b = el.getBoundingClientRect();
      if (!b.width) return;
      el.classList.toggle('face-left', b.left + b.width / 2 > innerWidth / 2);
      document.dispatchEvent(new Event('mascot-moved'));   // the quick-chat bubble follows
    }

    function place() {
      if (!el || !pos || el.classList.contains('docked')) return;
      const r = room();
      el.style.left = `${MARGIN + clamp01(pos.x) * r.w}px`;
      el.style.top = `${MARGIN + clamp01(pos.y) * r.h}px`;
      el.style.bottom = 'auto';
      face();
    }

    function setPx(left, top) {
      const r = room();
      pos = { x: r.w ? clamp01((left - MARGIN) / r.w) : 0, y: r.h ? clamp01((top - MARGIN) / r.h) : 1 };
      place();
    }

    let saveTimer = null;
    function save() {               // once the movement stops, not on every key repeat
      clearTimeout(saveTimer);
      saveTimer = setTimeout(() => {
        if (pos) callRaw('ui_prefs_set', { mascot: { x: +pos.x.toFixed(4), y: +pos.y.toFixed(4) } });
      }, 300);
    }

    function pose(name) {
      if (!img || !POSES.includes(name)) return;
      el.dataset.pose = name;
      img.onload = () => { img.hidden = false; el.classList.add('has-art'); };
      img.onerror = () => { img.hidden = true; el.classList.remove('has-art'); };
      img.src = `mascot/${name}.png`;
    }

    /* What Walis is doing, most important first: a danger button is on screen,
     * then a reaction (done, oops…), then running work, then sit or sleep. */
    const SLEEP_AFTER = 120000;
    const WHILE_CALLING = {
      scan: 'search', clean: 'vacuum', app_uninstall: 'vacuum', force_remove: 'vacuum',
      move_leftovers: 'vacuum', bin_purge: 'vacuum',
    };
    const WHILE_RUNNING = {          // long jobs: the page polls these until running is false
      temp_scan_progress: 'search', screens_progress: 'search', temp_clean_progress: 'vacuum',
      caches_progress: 'vacuum', hidden_progress: 'vacuum', chat_progress: 'think',
    };
    const busy = new Map();          // method -> pose
    let caution = false, reaction = null, reactionTimer = null, sleepTimer = null, asleep = false, listening = false;

    function update() {
      const work = [...busy.values()];
      const next = caution ? 'caution'
        : reaction || ['vacuum', 'search', 'think'].find(p => work.includes(p)) || (listening ? 'listen' : asleep ? 'sleep' : 'sit');
      if (el && el.dataset.pose !== next) pose(next);
    }

    function flash(name, ms = 4000) {
      clearTimeout(reactionTimer);
      reaction = name;
      wake();
      reactionTimer = setTimeout(() => { reaction = null; update(); }, ms);
    }

    function wake() {
      asleep = false;
      clearTimeout(sleepTimer);
      sleepTimer = setTimeout(() => { asleep = true; update(); }, SLEEP_AFTER);
      update();
    }

    function before(method) {
      if (WHILE_CALLING[method]) { busy.set(method, WHILE_CALLING[method]); wake(); }
    }

    function after(method, r) {
      if (WHILE_CALLING[method]) busy.delete(method);
      else if (WHILE_RUNNING[method]) {
        if (r && r.running) busy.set(method, WHILE_RUNNING[method]); else busy.delete(method);
      } else return;
      update();
    }

    function onClick() {
      if (!el.classList.contains('docked') && state.page !== 'chat') { quickChat.toggle(); return; }   // floating: open the quick chat
      flash('wave', 2500);
    }

    /* "Click me to ask anything": shown once, the first time he floats; the click that opens the chat saves that it was seen. */
    let hintEl = null, hintSeen = true, hintShown = false;
    function hint() {
      if (!el || !hintEl || hintSeen || hintShown || el.classList.contains('docked')) return;
      hintShown = true; hintEl.hidden = false;
      setTimeout(() => { hintEl.hidden = true; }, 6000);
    }
    function hintDone() {
      if (hintSeen) return;
      hintSeen = true;
      if (hintEl) hintEl.hidden = true;
      callRaw('ui_prefs_set', { quick_chat_seen: true });
    }
    const unread = b => { if (el) el.classList.toggle('has-unread', !!b); };
    const setListening = b => { listening = !!b; update(); };
    const focusMe = () => { if (el) el.focus(); };

    function init() {
      el = $('#mascot');
      img = $('#mascot-art');
      if (!el) return;
      POSES.forEach(p => { new Image().src = `mascot/${p}.png`; });   // no flicker on a pose change
      flash('wave', 3000);
      hintEl = h('span', { class: 'mascot-hint', 'aria-hidden': 'true', text: 'Click me to ask anything' });
      hintEl.hidden = true;
      el.appendChild(hintEl);

      new MutationObserver(() => { caution = !!$('#modals .modal-foot .btn.danger'); update(); })
        .observe($('#modals'), { childList: true, subtree: true });
      ['pointerdown', 'pointermove', 'keydown'].forEach(t => addEventListener(t, () => { if (asleep) wake(); else { clearTimeout(sleepTimer); sleepTimer = setTimeout(() => { asleep = true; update(); }, SLEEP_AFTER); } }, { passive: true }));
      document.addEventListener('input', e => { if (e.target.closest && e.target.closest('.chat-input')) flash('listen', 2500); });

      let drag = null;
      el.addEventListener('pointerdown', e => {
        if (e.button !== 0) return;
        if (el.classList.contains('docked')) { onClick(); return; }   // no dragging out of the card
        const rect = el.getBoundingClientRect();
        drag = { id: e.pointerId, sx: e.clientX, sy: e.clientY, dx: e.clientX - rect.left, dy: e.clientY - rect.top, moved: false };
        el.setPointerCapture(e.pointerId);
        e.preventDefault();
      });
      el.addEventListener('pointermove', e => {
        if (!drag || e.pointerId !== drag.id) return;
        if (!drag.moved && Math.hypot(e.clientX - drag.sx, e.clientY - drag.sy) < DRAG_MIN) return;
        if (!drag.moved) { drag.moved = true; el.classList.add('dragging'); }
        setPx(e.clientX - drag.dx, e.clientY - drag.dy);
      });
      const end = e => {
        if (!drag || e.pointerId !== drag.id) return;
        const moved = drag.moved;
        drag = null;
        el.classList.remove('dragging');
        if (el.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId);
        if (moved) save(); else if (e.type === 'pointerup') onClick();
      };
      el.addEventListener('pointerup', end);
      el.addEventListener('pointercancel', end);

      el.addEventListener('keydown', e => {
        if ((e.key === 'Enter' || e.key === ' ') && e.target === el) { e.preventDefault(); onClick(); return; }
        const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
        if (!d || el.classList.contains('docked')) return;
        e.preventDefault();
        const rect = el.getBoundingClientRect();
        setPx(rect.left + d[0] * STEP, rect.top + d[1] * STEP);
        save();
      });

      addEventListener('resize', () => { place(); face(); });
      callRaw('ui_prefs').then(p => {
        const m = p && !p.error && p.mascot;
        if (m && Number.isFinite(m.x) && Number.isFinite(m.y)) { pos = { x: clamp01(m.x), y: clamp01(m.y) }; place(); }
        hintSeen = !(p && !p.error && !p.quick_chat_seen);   // an unreadable answer means no hint
      });
    }

    return { init, dock, pose, flash, before, after, hint, hintDone, unread, setListening, focusMe };
  })();

  // ================================================================== quick chat (click Walis anywhere but the Overview)
  const quickChat = (() => {
    const PAGE_CHIPS = {
      storage: ['What takes space?', 'Which folders are biggest?'],
      apps: ['Which apps take the most space?', 'What can I uninstall?'],
      clean: ['What can I clean?', 'Clear temp files'],
      screens: ['Which screenshots can I delete?', 'Analyze my screenshots'],
      bin: ['What is in the Recycle Bin?', 'Undo the last clean'],
    };
    const W = 340, H = 430, GAP = 12, PAD = 8;
    let box = null, input = null, chips = null, isOpen = false;

    function build() {
      input = h('textarea', { id: 'qc-input', rows: '1', placeholder: 'Ask Walis…', 'aria-label': 'Message to Walis' });
      const grow = () => { input.style.height = 'auto'; input.style.height = Math.min(110, input.scrollHeight) + 'px'; };
      const send = text => {
        const t = (text ?? input.value).trim();
        if (!t || state.chatBusy) return;
        input.value = ''; grow();
        ask(t);
        refreshChips();
      };
      input.addEventListener('input', grow);
      input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } });
      const sendBtn = h('button', { class: 'send-btn chat-send-btn', type: 'button', 'aria-label': 'Send', onclick: () => send() }, h('span', { html: ICON.send, style: { display: 'inline-flex' } }));
      sendBtn.disabled = state.chatBusy;
      chips = h('div', { class: 'chips qc-chips', role: 'group', 'aria-label': 'Suggestions' });
      chips.send = send;
      box = h('div', { class: 'quick-chat', id: 'quick-chat', role: 'dialog', 'aria-label': 'Ask Walis' },
        h('div', { class: 'qc-head' },
          h('b', { text: 'Ask Walis' }),
          h('button', { class: 'btn ghost small', type: 'button', onclick: () => { close(); go('chat'); } }, 'Open full assistant'),
          h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Close', html: ICON.close, onclick: () => close(true) })),
        h('div', { class: 'qc-body' }),
        chips,
        h('div', { class: 'chat-input' }, input, sendBtn));
      box.hidden = true;
      document.body.appendChild(box);
    }

    function refreshChips() {
      const empty = getChatLog().childElementCount === 0;
      chips.hidden = !empty;
      if (!empty) return;
      chips.replaceChildren(...(PAGE_CHIPS[state.page] || CHAT_CHIPS).map(c => h('button', { class: 'chip', type: 'button', onclick: () => chips.send(c) }, c)));
    }

    function reposition() {
      if (!isOpen) return;
      const m = $('#mascot').getBoundingClientRect();
      box.classList.toggle('narrow', innerWidth < 520);
      if (innerWidth < 520) { box.style.left = box.style.top = ''; box.dataset.side = 'sheet'; return; }
      const w = Math.min(W, innerWidth - 2 * PAD), hh = Math.min(H, innerHeight - 2 * PAD);
      let left = Math.min(Math.max(PAD, m.left + m.width / 2 - w / 2), innerWidth - w - PAD), top, side;
      if (m.top - GAP - hh >= PAD) { top = m.top - GAP - hh; side = 'above'; }
      else if (m.bottom + GAP + hh <= innerHeight - PAD) { top = m.bottom + GAP; side = 'below'; }
      else {
        side = 'side';
        left = m.right + GAP + w <= innerWidth - PAD ? m.right + GAP : Math.max(PAD, m.left - GAP - w);
        top = Math.min(Math.max(PAD, m.top + m.height / 2 - hh / 2), innerHeight - hh - PAD);
      }
      Object.assign(box.style, { left: `${left}px`, top: `${top}px`, width: `${w}px`, height: `${hh}px` });
      box.dataset.side = side;
      box.style.setProperty('--tx', `${Math.min(w - 24, Math.max(24, m.left + m.width / 2 - left))}px`);
    }

    function open() {
      if (isOpen || $('#page-chat') && state.page === 'chat') return;
      if (!box) build();
      box.querySelector('.qc-body').appendChild(getChatLog());
      box.hidden = false; isOpen = true;
      $('#mascot').setAttribute('aria-expanded', 'true');
      refreshChips(); reposition(); scrollChat();
      mascot.setListening(true); mascot.unread(false); mascot.hintDone();
      callRaw('chat_warm');
      input.focus();
    }

    function close(refocus) {
      if (!isOpen) return;
      box.hidden = true; isOpen = false;
      $('#mascot').setAttribute('aria-expanded', 'false');
      mascot.setListening(false);
      if (refocus) mascot.focusMe();
    }

    const toggle = () => (isOpen ? close(true) : open());

    function init() {
      document.addEventListener('mascot-moved', () => {
        if (!isOpen) return;
        if ($('#mascot').classList.contains('docked')) close(); else reposition();    // on the Overview he sits in the card
      });
      addEventListener('resize', reposition);
      document.addEventListener('keydown', e => {
        if (e.key === 'Escape' && isOpen && !$('#modals').firstElementChild) { e.preventDefault(); close(true); }
        if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k') {
          e.preventDefault();
          if (state.page === 'overview' || state.page === 'chat') go('chat'); else toggle();
        }
      });
      document.addEventListener('pointerdown', e => {
        if (!isOpen || e.target.closest('#quick-chat, #mascot, #modals')) return;
        close();
      });
    }

    return { open, close, toggle, init, reposition, isOpen: () => isOpen };
  })();

  // ================================================================== theme (green, or black and white)
  function showTheme(name) {
    const theme = name === 'mono' ? 'mono' : 'green';
    document.documentElement.dataset.theme = theme;
    $$('[data-theme-pick]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.themePick === theme)));
  }

  function initTheme() {
    $$('[data-theme-pick]').forEach(b => b.addEventListener('click', () => {
      showTheme(b.dataset.themePick);
      callRaw('ui_prefs_set', { theme: b.dataset.themePick });
    }));
    return callRaw('ui_prefs').then(p => showTheme(p && !p.error && p.theme));
  }

  // ================================================================== boot
  let started = false;
  function start() {
    if (started) return;
    if (!api()) return;
    started = true;
    $$('.nav button').forEach(b => b.addEventListener('click', () => go(b.dataset.page)));
    // badges and spinners change a button's width: keep the bubble lined up
    if (window.ResizeObserver) {
      const ro = new ResizeObserver(() => moveGlider());
      $$('.nav button').forEach(b => ro.observe(b));
    }
    addEventListener('resize', moveGlider);
    mascot.init();
    quickChat.init();
    $('#drawer-backdrop').addEventListener('click', () => drawer.close());
    // the saved theme first, so the page is drawn once in the right colours
    initTheme().finally(() => { go('overview'); setTimeout(() => autoScreens(), 2500); });   // new screenshots, read in the background
  }

  function boot() {
    if (/(^|[?&])mock\b/.test(location.search.slice(1))) {
      const s = document.createElement('script');
      s.src = 'mock.js';
      s.onload = start;
      s.onerror = () => toast('mock.js could not be loaded.', 'error');
      document.head.appendChild(s);
      return;
    }
    window.addEventListener('pywebviewready', start);
    if (api()) start();
    else {
      // The bridge usually fires pywebviewready; poll briefly as a fallback.
      let n = 0;
      const t = setInterval(() => { if (started || ++n > 100) clearInterval(t); else if (api()) start(); }, 100);
      setTimeout(() => {
        if (!started) clear($('#page-overview'), h('div', { class: 'empty' },
          h('h2', { text: 'Waiting for Linis…' }),
          h('p', { class: 'muted', text: 'This page is the Linis app window. Start it with  linis gui . (For a design preview in a browser, add ?mock to the address.)' })));
      }, 2500);
    }
  }

  // expose a little for debugging in the dev console
  window.Linis = { go, call, state, toast, mascot };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

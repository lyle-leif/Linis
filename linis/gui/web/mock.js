/* Dev-only fake API so the page can be previewed in a normal browser: open index.html?mock
 * Loaded by app.js ONLY when the address contains ?mock. Never used by the real app.
 * Every value here is made up.
 */
'use strict';

(() => {
  const GB = 1024 ** 3, MB = 1024 ** 2;
  const now = () => Date.now() / 1000;
  const wait = (ms) => new Promise(r => setTimeout(r, ms));
  const H = 'C:\\Users\\you';

  let freeBytes = 38.4 * GB;
  let nextBatch = 40;

  const suggestions = [
    { id: 1, name: 'Win11_23H2_x64.iso', path: H + '\\Downloads\\Win11_23H2_x64.iso', size: 6.2 * GB, confidence: 'high', summary: 'Windows installer disc image', reasons: ['installer already used', 'not opened in 214 days'], marked: true, checked: true },
    { id: 2, name: 'Setup-Zoom (1).exe', path: H + '\\Downloads\\Setup-Zoom (1).exe', size: 92 * MB, confidence: 'high', summary: 'Installer', reasons: ['exact duplicate of Setup-Zoom.exe'], marked: false, checked: false },
    { id: 3, name: 'photos-backup.zip', path: H + '\\Desktop\\photos-backup.zip', size: 2.1 * GB, confidence: 'medium', summary: '1,204 photos (.jpg)', reasons: ['every photo is also in Pictures\\2023'], marked: false, checked: false },
    { id: 4, name: 'node-v18.msi', path: H + '\\Downloads\\node-v18.msi', size: 31 * MB, confidence: 'high', summary: 'Installer for Node.js 18', reasons: ['newer version installed'], marked: true, checked: false },
    { id: 5, name: 'video-render-old.mp4', path: H + '\\Videos\\video-render-old.mp4', size: 870 * MB, confidence: 'low', summary: 'Video, 12 minutes', reasons: ['similar name to a newer file'], marked: false, checked: false },
    { id: 6, name: 'thesis_final_FINAL.docx.tmp', path: H + '\\Documents\\~$thesis_final_FINAL.docx', size: 162, confidence: 'medium', summary: 'Word lock file', reasons: ['left behind by Word'], marked: false, checked: false },
  ];

  const apps = [
    { name: 'Adobe Premiere Pro 2024', publisher: 'Adobe', version: '24.1', total: 14.6 * GB, program: 9.1 * GB, data: 5.5 * GB, last_active: now() - 86400 * 40, protected: null, hint: 'Media cache is 4.8 GB', can_uninstall: true },
    { name: 'CapCut', publisher: 'Bytedance', version: '3.9.0', total: 6.3 * GB, program: 1.1 * GB, data: 5.2 * GB, last_active: now() - 86400 * 3, protected: null, hint: 'Has your projects inside', can_uninstall: true },
    { name: 'Microsoft Edge', publisher: 'Microsoft', version: '120.0', total: 2.4 * GB, program: 1.5 * GB, data: 0.9 * GB, last_active: now() - 3600, protected: 'part of Windows', hint: 'Windows needs it', can_uninstall: false },
    { name: 'Steam', publisher: 'Valve', version: '2.10', total: 41.2 * GB, program: 0.6 * GB, data: 40.6 * GB, last_active: now() - 86400 * 100, protected: null, hint: 'Games are 40 GB', can_uninstall: true },
    { name: 'Spotify', publisher: 'Spotify AB', version: '1.2.26', total: 1.8 * GB, program: 0.3 * GB, data: 1.5 * GB, last_active: now() - 86400, protected: null, hint: 'Offline songs cache', can_uninstall: true },
    { name: 'NVIDIA Graphics Driver', publisher: 'NVIDIA', version: '546.33', total: 1.2 * GB, program: 1.2 * GB, data: 0, last_active: null, protected: 'driver — your screen needs it', hint: '', can_uninstall: false },
  ];

  const bin = [
    { id: 31, label: 'Clean: 4 files', started_at: now() - 86400 * 2, items: 4, bytes: 1.3 * GB },
    { id: 35, label: 'CapCut leftovers', started_at: now() - 7200, items: 3, bytes: 812 * MB },
  ];

  const plan = (name) => {
    const a = apps.find(x => x.name === name);
    if (!a) return { error: `No single installed app matches '${name}'.` };
    const base = H + '\\AppData\\Local\\' + name.replace(/\s+/g, '');
    const work = name === 'CapCut' ? [{ path: H + '\\AppData\\Local\\CapCut\\User Data\\Projects', size: 2.4 * GB }] : [];
    return {
      name: a.name, total: a.total, program: a.program, data: a.data, protected: a.protected, hint: a.hint,
      can_uninstall: a.can_uninstall, install_location: 'C:\\Program Files\\' + name, work,
      targets: [
        { path: 'C:\\Program Files\\' + name, size: a.program, ok: true, reason: null },
        { path: base, size: a.data * 0.7, ok: true, reason: null },
        { path: H + '\\Documents\\' + name, size: 120 * MB, ok: false, reason: 'in Documents — looks like your files' },
      ],
      cache: [{ path: base + '\\Cache', size: a.data * 0.4, ok: true, reason: null }, { path: base + '\\GPUCache', size: 40 * MB, ok: true, reason: null }],
      cache_total: a.data * 0.4 + 40 * MB, running: name === 'Spotify' ? ['Spotify.exe'] : [],
    };
  };

  let installed = new Set(apps.map(a => a.name));
  let uninstallTries = 0;

  const api = {
    async overview() {
      await wait(200);
      const by = { high: { count: 0, bytes: 0 }, medium: { count: 0, bytes: 0 }, low: { count: 0, bytes: 0 } };
      suggestions.forEach(s => { by[s.confidence].count++; by[s.confidence].bytes += s.size; });
      const t = suggestions.filter(s => s.marked && s.checked);
      return {
        version: '0.7.0', disk: { drive: 'C:', total: 476 * GB, free: freeBytes, used: 476 * GB - freeBytes },
        last_scan: { when: now() - 86400 * 2 - 3000, files: 184233 },
        suggestions: by, ticked: { count: t.length, bytes: t.reduce((a, s) => a + s.size, 0) },
        bin: { linis_bytes: bin.reduce((a, b) => a + b.bytes, 0), batches: bin.length },
        top_apps: apps.filter(a => !a.protected).sort((a, b) => b.total - a.total).slice(0, 5).map(a => ({ name: a.name, total: a.total, can_uninstall: a.can_uninstall })),
        top_folders: [
          { path: H + '\\Videos', size: 61 * GB, hint: 'Your videos' },
          { path: 'C:\\Program Files (x86)\\Steam\\steamapps', size: 40.2 * GB, hint: 'Steam games' },
          { path: H + '\\Downloads', size: 18.7 * GB, hint: 'Downloads — installers pile up here' },
          { path: H + '\\AppData\\Local\\CapCut', size: 5.2 * GB, hint: 'CapCut data and cache' },
          { path: 'C:\\Windows\\SoftwareDistribution', size: 3.1 * GB, hint: 'Windows Update files' },
        ],
      };
    },
    async storage_report(refresh) {
      await wait(refresh ? 1800 : 300);
      return {
        created_at: now() - (refresh ? 0 : 3600 * 5),
        sections: [
          { title: 'Your folders', path: H, total: 102 * GB, rows: [
            { path: H + '\\Videos', size: 61 * GB, hint: 'Your videos', estimated: false },
            { path: H + '\\Downloads', size: 18.7 * GB, hint: 'Installers pile up here', estimated: false },
            { path: H + '\\Documents', size: 9.4 * GB, hint: 'Your documents', estimated: false },
            { path: H + '\\OneDrive', size: 6.1 * GB, hint: 'Synced with OneDrive', estimated: true },
          ] },
          { title: 'Hidden app data (AppData)', path: H + '\\AppData', total: 24 * GB, rows: [
            { path: H + '\\AppData\\Local\\CapCut', size: 5.2 * GB, hint: 'CapCut data and cache', estimated: false },
            { path: H + '\\AppData\\Local\\Temp', size: 3.3 * GB, hint: 'Temporary files — safe to clear', estimated: false },
            { path: H + '\\AppData\\Roaming\\Spotify', size: 1.5 * GB, hint: 'Offline songs', estimated: false },
          ] },
        ],
      };
    },
    async folder(path) {
      await wait(250);
      if (path === 'C:\\nope') return { error: `${path} is not a folder (or it no longer exists).` };
      const parent = path.includes('\\') && !/^[A-Za-z]:\\?$/.test(path) ? path.replace(/\\[^\\]+\\?$/, '') || null : null;
      return {
        path, parent: parent && /^[A-Za-z]:$/.test(parent) ? parent + '\\' : parent,
        summary: 'Mostly videos (.mp4), 312 files. Biggest: Trip 2023 (12.4 GB).', size: 61 * GB,
        items: [
          { name: 'Trip 2023', path: path + '\\Trip 2023', is_dir: true, size: 12.4 * GB, summary: '84 videos (.mp4), last changed 8 months ago', can_clean: 'No: your own files', estimated: false },
          { name: 'Renders', path: path + '\\Renders', is_dir: true, size: 8.1 * GB, summary: 'Exported videos; 3 have newer versions', can_clean: 'Maybe: 3 older renders', estimated: false },
          { name: 'Captures', path: path + '\\Captures', is_dir: true, size: 2.2 * GB, summary: 'Screen recordings', can_clean: 'No: your own files', estimated: true },
          { name: 'video-render-old.mp4', path: path + '\\video-render-old.mp4', is_dir: false, size: 870 * MB, summary: 'Video, 12 minutes', can_clean: 'Yes: older copy of a render', estimated: false },
          { name: '<script>alert(1)</script>.txt', path: path + '\\<script>alert(1)</script>.txt', is_dir: false, size: 2048, summary: 'Text file with a weird <b>name</b> (escaping test)', can_clean: '', estimated: false },
        ],
      };
    },
    async apps_list(refresh) {
      await wait(refresh ? 1500 : 250);
      const list = apps.filter(a => installed.has(a.name));
      return { measured_at: now() - 3600, total: list.reduce((a, x) => a + x.total, 0), apps: list };
    },
    async app_plan(name) { await wait(250); return plan(name); },
    async app_uninstall(name) {
      await wait(2500);
      const a = apps.find(x => x.name === name);
      if (a && a.protected) return { error: `Linis won't uninstall ${name}: ${a.protected}.` };
      uninstallTries++;
      if (name === 'Steam' && uninstallTries % 2 === 1) return { started: true, gone: false, message: 'The uninstaller closed, but Windows still lists Steam.' };
      installed.delete(name);
      return { started: true, gone: true, message: 'Windows no longer lists it.' };
    },
    async app_is_installed(name) { await wait(400); if (name === 'Steam') installed.delete(name); return { installed: installed.has(name) }; },
    async leftovers(name, mode) {
      await wait(500);
      if (mode !== 'cache' && installed.has(name)) return { error: `${name} is still installed. Leftovers are only removed after its uninstaller has finished.` };
      const p = plan(name);
      if (mode === 'cache') {
        if (p.running.length) return { error: `${name} is running (${p.running[0]}). Close it first.` };
        return { items: p.cache, total: p.cache_total, too_big: [], evict_bytes: 0, bin_off: false, running: [], kept: [] };
      }
      const items = [{ path: H + '\\AppData\\Local\\' + name, size: 3.1 * GB }, { path: H + '\\AppData\\Roaming\\' + name, size: 210 * MB }];
      if (mode === 'all') items.push(...p.work);
      const big = name === 'CapCut' ? [{ path: H + '\\AppData\\Local\\' + name, size: 3.1 * GB }] : [];
      return { items, total: items.reduce((a, x) => a + x.size, 0), too_big: big, evict_bytes: name === 'CapCut' ? 650 * MB : 0, bin_off: false, running: [],
        kept: [{ path: H + '\\Documents\\' + name, reason: 'in Documents — looks like your files' }] };
    },
    async move_leftovers(name, mode, confirm) {
      await wait(1200);
      const lo = await api.leftovers(name, mode);
      if (lo.error) return lo;
      const bigSet = new Set(lo.too_big.map(x => x.path));
      const moved = lo.items.filter(i => !bigSet.has(i.path));
      const permanent = confirm === 'delete' ? lo.too_big : [];
      const skipped = confirm === 'delete' ? [] : lo.too_big.map(x => ({ path: x.path, reason: 'too big for the Recycle Bin (not confirmed)' }));
      const before = freeBytes;
      freeBytes += permanent.reduce((a, x) => a + x.size, 0);
      const id = nextBatch++;
      const mb = moved.reduce((a, x) => a + x.size, 0);
      if (moved.length) bin.push({ id, label: `${name} ${mode === 'cache' ? 'cache' : 'leftovers'}`, started_at: now(), items: moved.length, bytes: mb });
      return { batch_id: id, moved, permanent, skipped, moved_bytes: mb, free_before: before, free_after: freeBytes };
    },
    async bin_list() { await wait(200); return { batches: bin.slice().sort((a, b) => b.started_at - a.started_at) }; },
    async bin_purge(id, confirm) {
      await wait(900);
      if (confirm !== 'delete') return { error: 'Type delete to confirm. Nothing was deleted.' };
      const i = bin.findIndex(b => b.id === id);
      if (i < 0) return { error: 'That batch isn\'t in the Recycle Bin any more.' };
      const [b] = bin.splice(i, 1);
      freeBytes += b.bytes;
      return { purged: Array.from({ length: b.items }, (_, k) => ['item' + k, 1]), missing: [], failed: [], bytes_freed: b.bytes };
    },
    async open_target(t) { await wait(100); console.log('[mock] open_target', t); return { ok: true }; },
    async suggestions() { await wait(250); return { items: suggestions.map(s => ({ ...s })) }; },
    async mark(ids) {
      await wait(200);
      const out = { marked: [], refused: [], warnings: [], needs_override: [] };
      ids.forEach(id => {
        const s = suggestions.find(x => x.id === id);
        if (!s) return;
        if (s.id === 6) { out.refused.push({ id, reasons: ['Word has this document open'] }); return; }
        if (s.confidence === 'low') { out.needs_override.push({ id, name: s.name, evidence: ['Linis\'s proof is weak (low confidence): similar name to a newer file', 'opened 9 days ago'] }); return; }
        s.marked = true; s.checked = true; out.marked.push(id);
      });
      return out;
    },
    async confirm_override(ids) {
      await wait(200);
      ids.forEach(id => { const s = suggestions.find(x => x.id === id); if (s) { s.marked = true; s.checked = true; } });
      return { marked: ids, refused: [], warnings: [], needs_override: [] };
    },
    async unmark(ids) { await wait(150); ids.forEach(id => { const s = suggestions.find(x => x.id === id); if (s) { s.marked = false; s.checked = false; } }); return { ok: true }; },
    async set_checked(id, c) { await wait(100); const s = suggestions.find(x => x.id === id); if (s) s.checked = !!c; return { ok: true }; },
    async quick() {
      await wait(300);
      let n = 0, b = 0;
      suggestions.filter(s => s.confidence === 'high' && !(s.marked && s.checked)).forEach(s => { s.marked = s.checked = true; n++; b += s.size; });
      return { marked: n, bytes: b };
    },
    async clean_preview() {
      await wait(400);
      const t = suggestions.filter(s => s.marked && s.checked);
      const items = t.map(s => ({ id: s.id, path: s.path, size: s.size, reason: s.id === 3 ? 'changed since the scan — scan again' : null }));
      return { items, total: items.filter(i => !i.reason).reduce((a, x) => a + x.size, 0), big_batch: items.length > 3 };
    },
    async clean(confirm) {
      await wait(1200);
      if (confirm !== true) return { error: 'Cleaning needs your confirmation. Nothing was moved.' };
      const t = suggestions.filter(s => s.marked && s.checked && s.id !== 3);
      if (!t.length) return { error: 'Nothing is ticked (or nothing passed the safety re-check).' };
      const bytes = t.reduce((a, x) => a + x.size, 0);
      t.forEach(s => suggestions.splice(suggestions.indexOf(s), 1));
      const id = nextBatch++;
      bin.push({ id, label: `Clean: ${t.length} files`, started_at: now(), items: t.length, bytes });
      return { batch_id: id, recycled: t.length, bytes, skipped: [], error: null };
    },
    async undo() { await wait(700); return { batch_id: 31, label: 'Clean: 4 files', restored: [['a', 'b'], ['c', 'd']], failed: [] }; },
    async history() {
      await wait(150);
      return { batches: [
        { id: 31, label: 'Clean: 4 files', started_at: now() - 86400 * 2, status: 'in bin', recycled: 4, in_bin: 4, restored: 0, purged: 0, total_bytes: 1.3 * GB },
        { id: 22, label: 'Clean: 12 files', started_at: now() - 86400 * 20, status: 'purged', recycled: 12, in_bin: 0, restored: 1, purged: 11, total_bytes: 4.4 * GB },
      ] };
    },
    async scan() { await wait(4000); return { files: 184501, seconds: 4.0, suggestions: suggestions.length }; },
    async chat(text) {
      await wait(1400);
      const t = text.toLowerCase();
      const base = { tables: [], pending_action: null, overrides: [], model: 'mock (no model)' };
      if (t.includes('apps')) {
        return { ...base, text: 'Your **biggest apps**:\n- Steam — `41.2 GB` (games)\n- Adobe Premiere Pro — 14.6 GB\n- CapCut — 6.3 GB\n\nWant me to remove one? I\'ll always ask first.',
          tables: [{ title: 'Apps by size', columns: ['App', 'Total', 'Last active'], rows: [['Steam', '41.2 GB', '100 days ago'], ['Adobe Premiere Pro 2024', '14.6 GB', '40 days ago'], ['CapCut', '6.3 GB', '3 days ago']] }] };
      }
      if (t.includes('remove') || t.includes('delete capcut')) return { ...base, text: 'OK — I\'ll open the removal steps for **CapCut**.', pending_action: { kind: 'remove_app', app: 'CapCut', target: null, summary: 'Removing CapCut…' } };
      if (t.includes('temp')) return { ...base, text: 'Temporary files are in `AppData\\Local\\Temp` (3.3 GB).', pending_action: { kind: 'open', app: null, target: 'ms-settings:storagesense', summary: 'Open Storage Sense in Settings' } };
      if (t.includes('clean')) return { ...base, text: 'I found **6.3 GB** Linis can prove is safe:\n- an old Windows ISO (6.2 GB)\n- a duplicate Zoom installer\n\nI can tick the proven ones for you.', pending_action: { kind: 'quick', app: null, target: null, summary: 'Tick 2 proven files (6.3 GB)' } };
      if (t.includes('video')) return { ...base, text: 'That file looks risky to tick.', overrides: [{ id: 5, name: 'video-render-old.mp4', evidence: ['Linis\'s proof is weak (low confidence)', 'personal file (video) — Linis never picks these on its own'] }] };
      return { ...base, text: 'Most of your space is in **Videos** (61 GB) and **Steam** games (40 GB).\nEscaping test: <img src=x onerror=alert(1)> stays as text.',
        tables: [{ title: 'Biggest folders', columns: ['Size', 'Folder'], rows: [['61.0 GB', H + '\\Videos'], ['40.2 GB', 'Steam games'], ['18.7 GB', H + '\\Downloads']] }] };
    },
  };

  window.pywebview = { api };
  window.dispatchEvent(new Event('pywebviewready'));
})();

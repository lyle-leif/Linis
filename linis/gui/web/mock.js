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
    { name: 'Python 3.14.3 (64-bit)', publisher: 'Python Software Foundation', version: '3.14.3', total: 310 * MB, program: 290 * MB, data: 20 * MB, last_active: now() - 86400 * 2, protected: 'programming tool — Linis protects everything related to programming', hint: '', can_uninstall: false },
    { name: 'Orphan Recorder', publisher: 'Nobody', version: '1.0', total: 640 * MB, program: 600 * MB, data: 40 * MB, last_active: now() - 86400 * 400, protected: 'it has no uninstaller registered', hint: '', can_uninstall: false },
  ];
  // dev_tool / hard_block / can_force / has_uninstaller, as linis.gui.api adds them.
  const HARD = { 'Microsoft Edge': 'part of Windows, a driver or a shared runtime — other apps need it',
    'NVIDIA Graphics Driver': 'part of Windows, a driver or a shared runtime — other apps need it' };
  apps.forEach(a => {
    a.dev_tool = a.name.startsWith('Python');
    a.hard_block = HARD[a.name] || null;
    a.can_force = !a.hard_block;
    a.has_uninstaller = a.name !== 'Orphan Recorder';
  });

  // Made-up icons for the preview (never real logos): a coloured rounded square with a letter.
  const HUES = [145, 205, 265, 330, 25, 50, 180];
  const fakeIcon = (name, folder = false) => {
    const hue = HUES[[...String(name)].reduce((a, ch) => a + ch.charCodeAt(0), 0) % HUES.length];
    const body = folder
      ? `<path d="M4 14a4 4 0 0 1 4-4h10l4 4h18a4 4 0 0 1 4 4v18a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4z" fill="hsl(${hue} 70% 55%)"/>`
      : `<rect x="4" y="4" width="40" height="40" rx="10" fill="hsl(${hue} 65% 45%)"/><text x="24" y="31" font-family="Segoe UI,sans-serif" font-size="20" font-weight="700" fill="#fff" text-anchor="middle">${String(name).trim().charAt(0).toUpperCase()}</text>`;
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48">${body}</svg>`);
  };

  const bin = [
    { id: 31, label: 'Clean: 4 files', started_at: now() - 86400 * 2, items: 4, bytes: 1.3 * GB },
    { id: 35, label: 'CapCut leftovers', started_at: now() - 7200, items: 3, bytes: 812 * MB },
  ];

  // ---------------------------------------------------------------- screenshots (all made up)
  const DAY = 86400;
  const SHOTS_DIR = H + '\\OneDrive\\Pictures\\Screenshots';
  const svg = (inner, bg = '#f4f4f4') => 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="256" height="160" viewBox="0 0 256 160"><rect width="256" height="160" fill="${bg}"/>${inner}</svg>`);
  const lines = (x, y, n, w, c = '#c8c8c8', gap = 12) => Array.from({ length: n }, (_, k) =>
    `<rect x="${x}" y="${y + k * gap}" width="${w - (k % 3) * 18}" height="5" rx="2" fill="${c}"/>`).join('');
  const ART = {
    receipt: () => svg(`<rect x="70" y="10" width="116" height="140" rx="6" fill="#fff"/><rect x="70" y="10" width="116" height="30" rx="6" fill="#1a73e8"/><circle cx="128" cy="62" r="10" fill="#34a853"/>${lines(82, 84, 5, 92)}`, '#e8eef8'),
    school: () => svg(`<rect x="20" y="12" width="216" height="136" rx="4" fill="#fff"/><rect x="20" y="12" width="216" height="22" fill="#1e8e3e"/>${lines(34, 46, 7, 170, '#bdbdbd', 13)}`, '#eaeaea'),
    id_document: () => svg(`<rect x="28" y="24" width="200" height="112" rx="10" fill="#dfe9f7" stroke="#8aa4c8"/><rect x="42" y="44" width="52" height="64" rx="4" fill="#9fb3cf"/>${lines(106, 50, 5, 104, '#8aa4c8')}`, '#cfd8e3'),
    code: () => svg(`${lines(16, 18, 10, 150, '#569cd6', 13)}${lines(60, 24, 9, 120, '#ce9178', 13)}`, '#1e1e1e'),
    error: () => svg(`<rect x="44" y="36" width="168" height="88" rx="6" fill="#fff"/><circle cx="72" cy="72" r="14" fill="#e53935"/>${lines(96, 62, 3, 100)}<rect x="160" y="104" width="40" height="12" rx="3" fill="#1a73e8"/>`, '#2b5797'),
    chat: () => svg(`<rect x="14" y="16" width="120" height="22" rx="11" fill="#e4e6eb"/><rect x="120" y="48" width="120" height="22" rx="11" fill="#0084ff"/><rect x="14" y="80" width="96" height="22" rx="11" fill="#e4e6eb"/><rect x="140" y="112" width="100" height="22" rx="11" fill="#0084ff"/>`, '#fff'),
    meme: (c) => svg(`<rect x="40" y="18" width="176" height="104" fill="${c || '#c9a46c'}"/><circle cx="128" cy="70" r="28" fill="#f2d7a8"/><rect x="58" y="128" width="140" height="10" rx="3" fill="#fff"/>`, '#111'),
    game: (c) => svg(`<rect width="256" height="160" fill="${c || '#24324a'}"/><path d="M0 120 L70 70 L120 100 L190 50 L256 90 V160 H0z" fill="#3f6b3a"/><rect x="10" y="10" width="70" height="8" rx="3" fill="#e53935"/><rect x="10" y="22" width="50" height="8" rx="3" fill="#1e88e5"/>`, '#000'),
    social: () => svg(`<rect x="44" y="8" width="168" height="144" rx="8" fill="#fff"/><circle cx="62" cy="26" r="9" fill="#1877f2"/>${lines(78, 22, 1, 60)}<rect x="54" y="44" width="148" height="70" fill="#d7dfe9"/>${lines(54, 124, 2, 120)}`, '#f0f2f5'),
    shopping: () => svg(`${[0, 1, 2, 3].map(k => `<rect x="${16 + k * 60}" y="20" width="52" height="60" rx="6" fill="#fff"/><rect x="${16 + k * 60}" y="86" width="44" height="6" rx="2" fill="#f57224"/>`).join('')}${lines(16, 108, 3, 200)}`, '#f5f5f5'),
    map: () => svg(`<path d="M0 40 C60 60 120 20 256 50 V60 C120 30 60 70 0 50z" fill="#9fc5f8"/><path d="M30 160 L110 70 L180 90 L256 20" stroke="#4285f4" stroke-width="5" fill="none"/><circle cx="180" cy="90" r="8" fill="#ea4335"/>`, '#e8f0e0'),
    document: () => svg(`<rect x="58" y="8" width="140" height="150" fill="#fff"/>${lines(70, 24, 10, 110, '#c4c4c4', 12)}`, '#525659'),
    other: (c) => svg(`<rect x="0" y="0" width="256" height="24" fill="#fff"/>${lines(16, 40, 8, 200, c || '#c4c4c4', 13)}`, '#fafafa'),
    blank: (c) => svg('', c || '#ffffff'),
  };
  const KEEP = { receipt: 'Looks like a receipt or payment', school: 'Looks like school work', id_document: 'Looks like an ID or official document',
    code: 'Shows code', error: 'Shows an error message (may be needed to fix something)', document: 'Looks like a document' };
  const keepReason = (tags, personal) => { for (const t of tags) if (KEEP[t]) return KEEP[t]; return personal ? 'Looks personal' : null; };
  let shotId = 100;
  const shot = (name, daysAgo, kb, tags, caption, text, { personal = false, art = null, sug = null, w = 1920, hgt = 1080 } = {}) => {
    const id = ++shotId;
    const it = { id, name: `Screenshot ${name}.png`, size: Math.round(kb * 1024), mtime: now() - daysAgo * DAY, caption, tags,
      kept_reason: keepReason(tags, personal), width: w, height: hgt, blank: tags.includes('blank'), folder: SHOTS_DIR,
      suggestion: null, marked: false, checked: false, _text: text,
      thumb: art === false ? null : (art || ART[tags[0]] || ART.other)() };
    if (sug && !it.kept_reason) {
      it.suggestion = { confidence: sug[0], reasons: [sug[1]], keeper_name: sug[2] || null };
      suggestions.push({ id, name: it.name, path: SHOTS_DIR + '\\' + it.name, size: it.size, confidence: sug[0], kind: 'screenshot',
        summary: `Screenshot · ${tags.slice(0, 2).join(', ')}${caption ? ` · "${caption}"` : ''}`, reasons: [sug[1]], marked: false, checked: false });
    }
    return it;
  };
  const shots = [
    shot('2026-12-01 083112', 11, 412, ['receipt'], 'GCash payment confirmation to a store', 'GCash Ref No 5521 Amount sent PHP 1,250.00', { personal: true }),
    shot('2026-11-20 191540', 22, 388, ['receipt', 'shopping'], 'Shopee order receipt for headphones', 'Order # 2611 Total amount PHP 899'),
    shot('2026-11-18 210003', 24, 655, ['school'], 'Google Classroom assignment page', 'Google Classroom Assignment due Friday Science 9'),
    shot('2026-10-05 140221', 68, 702, ['school'], 'Science quiz module page', 'Quiz 3 Module 2 Learning activity sheet'),
    shot('2026-09-14 090417', 89, 520, ['id_document'], 'Front of an ID card', 'Republic of the Philippines PhilSys National ID', { personal: true }),
    shot('2026-12-09 223010', 3, 310, ['code', 'error'], 'Code editor with a Python error', 'Traceback (most recent call last) def main(): import os'),
    shot('2026-11-02 112233', 40, 280, ['error'], 'App crash message window', 'The application has stopped working error 0x80070005'),
    shot('2026-12-10 201512', 2, 244, ['chat'], 'Private chat with a friend', 'see you later at 7', { personal: true }),
    shot('2026-11-29 175801', 13, 260, ['chat'], 'Group chat about weekend plans', 'beach on saturday?'),
    shot('2026-05-16 221100', 210, 845, ['meme'], 'Cat meme with caption text', 'me at 3am lol', { sug: ['low', 'Meme screenshot, 210 days old'] }),
    shot('2026-12-04 120501', 8, 790, ['meme'], 'Dog meme about Mondays', 'monday again', { art: () => ART.meme('#7a9a6c') }),
    shot('2026-08-14 193030', 120, 2300, ['game'], 'Open world game landscape', 'Lv 52 quest complete', { sug: ['low', 'Game screenshot, 120 days old'] }),
    shot('2026-11-01 230145', 41, 1900, ['game'], 'Shooter game scoreboard', 'VICTORY 13 - 9', { art: () => ART.game('#3a2440'), sug: ['low', 'Game screenshot, 41 days old'] }),
    shot('2026-02-15 080808', 300, 640, ['social'], 'Social media post with a photo', 'Liked by 120 others', { sug: ['low', 'Social screenshot, 300 days old'] }),
    shot('2026-07-01 101010', 164, 18, ['blank'], '', '', { sug: ['medium', 'Blank or nearly blank screenshot'] }),
    shot('2026-07-01 101011', 164, 16, ['blank'], '', '', { art: () => ART.blank('#050505'), sug: ['medium', 'Blank or nearly blank screenshot'] }),
    shot('2026-10-22 161616', 51, 980, ['map'], 'Map directions to a mall', 'SM North EDSA 12 min'),
    shot('2026-11-11 111111', 31, 720, ['shopping'], 'Online shop product list', 'Add to cart'),
    shot('2026-10-30 093000', 43, 410, ['document'], 'PDF document page', 'Section 1 Introduction'),
    shot('2026-03-02 101511', 285, 530, ['other'], 'Web article about lighthouses', 'Ten facts about lighthouses',
      { art: () => ART.other('#9aa0a6'), sug: ['medium', 'Almost the same as Pictures\\Screenshots\\Screenshot 2026-03-02 101512.png (that one stays)', 'Screenshot 2026-03-02 101512.png'] }),
    shot('2026-03-02 101512', 285, 531, ['other'], 'Web article about lighthouses', 'Ten facts about lighthouses', { art: () => ART.other('#9aa0a6') }),
    shot('2026-12-06 070000', 6, 120, ['other'], 'Weather widget showing rain', 'Rain 27°', { art: false }),
    shot('2026-11-25 203000', 17, 450, ['other'], 'Music playlist on a phone', 'Liked songs 312'),
    shot('2026-12-07 185959', 5, 3100, ['other'], 'Desktop with a mountain wallpaper', '', { art: () => ART.game('#557') }),
  ];
  // New ones the next "Analyze" run picks up.
  const pendingShots = [
    shot('2026-12-11 090100', 1, 300, ['chat'], 'Class group chat announcement', 'no classes tomorrow'),
    shot('2026-12-11 120000', 1, 22, ['blank'], '', '', { sug: ['medium', 'Blank or nearly blank screenshot'] }),
    shot('2026-12-11 130500', 1, 500, ['receipt'], 'Maya cash-in receipt', 'Maya Reference No 8812', { personal: true }),
    shot('2026-12-11 151500', 1, 860, ['meme'], 'Reaction meme', 'bruh'),
    shot('2026-12-12 080000', 0.2, 410, ['error'], 'Wi-Fi not connected message', 'No internet error'),
    shot('2026-12-12 081500', 0.2, 610, ['other'], 'Calendar for next week', 'December'),
  ];
  // pending suggestions only show up once analyzed
  const pendingSug = [];
  pendingShots.forEach(p => { const k = suggestions.findIndex(s => s.id === p.id); if (k >= 0) pendingSug.push(...suggestions.splice(k, 1)); });
  let shotsRun = null;              // {start, n, textOnly, cancelled, finished}
  const shotsBlank = { running: false, i: 0, n: 0, current_name: '', done: false, message: '', cancelled: false, error: null, text_only: false, started_at: null, result: null };
  let shotsLast = { ...shotsBlank };
  const sugOf = (id) => suggestions.find(s => s.id === id);
  const shotOut = (s) => {
    const sg = sugOf(s.id);
    const { _text, ...rest } = s;       // the "OCR text" never leaves Python in the real app
    return { ...rest, marked: !!(sg && sg.marked), checked: !!(sg && sg.checked), suggestion: sg ? s.suggestion : null };
  };
  const shotsStatus = () => {
    const by = {};
    shots.forEach(s => s.tags.forEach(t => { by[t] = (by[t] || 0) + 1; }));
    const sug = suggestions.filter(s => s.kind === 'screenshot');
    return { total: shots.length + pendingShots.length, analyzed: shots.length, pending: pendingShots.length,
      kept: shots.filter(s => s.kept_reason).length,
      by_tag: Object.fromEntries(Object.entries(by).sort((a, b) => b[1] - a[1])),
      suggested: sug.length, suggested_bytes: sug.reduce((a, s) => a + s.size, 0), ocr: true, vision_model: 'qwen2.5vl:3b' };
  };
  const shotsTick = () => {
    if (!shotsRun || shotsRun.finished) return;
    const r = shotsRun;
    const frac = (Date.now() - r.start) / 5000;
    const i = r.n ? Math.min(r.n, Math.floor(frac * r.n) + 1) : 0;
    shotsLast = { ...shotsLast, i, n: r.n, current_name: r.n ? pendingShots[i - 1].name : '' };
    if (frac >= 1 || r.cancelled) {
      r.finished = true;
      const take = r.cancelled ? Math.max(0, i - 1) : r.n;
      const moved = pendingShots.splice(0, take);
      moved.forEach(s => { if (r.textOnly) { s.caption = ''; } shots.unshift(s); });
      const ids = new Set(moved.map(s => s.id));
      for (let k = pendingSug.length - 1; k >= 0; k--) if (ids.has(pendingSug[k].id)) suggestions.push(...pendingSug.splice(k, 1));
      const unchanged = shots.length - moved.length;
      shotsLast = { ...shotsLast, running: false, done: true, cancelled: !!r.cancelled,
        message: `Analyzed ${take} screenshot(s), ${unchanged} unchanged.` + (r.cancelled ? ' Stopped early; run it again to continue.' : ''),
        result: { analyzed: take, skipped: unchanged, failed: 0, seconds: (Date.now() - r.start) / 1000, vision_model: r.textOnly ? null : 'qwen2.5vl:3b', ocr: true } };
    }
  };

  const plan = (name) => {
    const a = apps.find(x => x.name === name);
    if (!a) return { error: `No single installed app matches '${name}'.` };
    const base = H + '\\AppData\\Local\\' + name.replace(/\s+/g, '');
    const work = name === 'CapCut' ? [{ path: H + '\\AppData\\Local\\CapCut\\User Data\\Projects', size: 2.4 * GB }] : [];
    return {
      name: a.name, publisher: a.publisher, version: a.version,
      total: a.total, program: a.program, data: a.data, protected: a.protected, hint: a.hint,
      can_uninstall: a.can_uninstall, install_location: 'C:\\Program Files\\' + name, work,
      dev_tool: a.dev_tool, hard_block: a.hard_block, can_force: a.can_force, has_uninstaller: a.has_uninstaller,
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
  let forceCancelOnce = true;

  // Force remove plans: CapCut keeps your projects; Steam is in Program Files (admin prompt);
  // Python is a programming tool (typed name); Edge / NVIDIA are never removed.
  const forcePlan = (name) => {
    const a = apps.find(x => x.name === name);
    if (!a) return { error: `No single installed app matches '${name}'.` };
    const flags = { dev_tool: a.dev_tool, hard_block: a.hard_block, can_force: a.can_force, has_uninstaller: a.has_uninstaller };
    const base = { name, app: name, registry_key: 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\' + name,
      running: [], needs_admin: false, blocked: a.hard_block, typed_name_required: a.dev_tool, too_big: [], work: [], free_now: freeBytes, ...flags };
    if (a.hard_block) return { ...base, program_folder: null, items: [], total: 0 };
    if (name === 'Spotify') return { ...base, program_folder: H + '\\AppData\\Roaming\\Spotify', items: [], total: 0, running: ['Spotify.exe', 'SpotifyWebHelper.exe'] };
    if (name === 'CapCut') {
      const items = [
        { path: H + '\\AppData\\Local\\CapCut\\Apps', size: 1.1 * GB, kind: 'program', ok: true, reason: '' },
        { path: H + '\\AppData\\Local\\CapCut\\User Data\\Cache', size: 2.6 * GB, kind: 'data', ok: true, reason: '' },
        { path: H + '\\AppData\\Roaming\\CapCut', size: 210 * MB, kind: 'data', ok: true, reason: '' },
        { path: H + '\\Desktop\\CapCut.lnk', size: 2048, kind: 'shortcut', ok: true, reason: '' },
        { path: H + '\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\CapCut\\CapCut.lnk', size: 1900, kind: 'shortcut', ok: true, reason: '' },
        { path: H + '\\AppData\\Local\\ByteDance', size: 90 * MB, kind: 'data', ok: false, reason: 'the publisher\'s folder (other apps may use it)' },
      ];
      return { ...base, program_folder: items[0].path, items, total: items.filter(i => i.ok).reduce((x, i) => x + i.size, 0),
        work: [{ path: H + '\\AppData\\Local\\CapCut\\User Data\\Projects', size: 2.4 * GB }] };
    }
    const prog = 'C:\\Program Files\\' + name;
    const items = [
      { path: prog, size: a.program, kind: 'program', ok: true, reason: '' },
      { path: H + '\\AppData\\Local\\' + name.split(' ')[0], size: a.data, kind: 'data', ok: true, reason: '' },
      { path: 'C:\\ProgramData\\Microsoft\\Windows\\Start Menu\\Programs\\' + name + '.lnk', size: 1500, kind: 'shortcut', ok: true, reason: '' },
    ];
    const tooBig = name === 'Steam' ? [{ path: prog, size: a.program }] : [];
    return { ...base, program_folder: prog, items, needs_admin: true, total: items.reduce((x, i) => x + i.size, 0), too_big: tooBig };
  };

  // ---------------------------------------------------------------- temporary files & caches (all made up)
  const TEMP = H + '\\AppData\\Local\\Temp';
  let tempSettings = { older_days: 7, destination: 'permanent', never: [], windows: false, auto: 'off' };
  let tempPlan = null;               // the page's plan dict (like temp_scan_result)
  let tempAll = [];                  // every item of the plan (the page gets the first 500)
  let tempScan = null, tempScanLast = { running: false, i: 0, n: 0, current_name: '', done: false, cancelled: false, error: null, started_at: null, result: null };
  let tempClean = null, tempCleanLast = { running: false, i: 0, n: 0, current_name: '', overflow: null, done: false, error: null, started_at: null, result: null };
  const BIN_CAP = 20 * GB;          // smaller than the mock Temp folder, so Recycle mode shows the overflow question
  let rnd = 7;
  const rand = () => { rnd = (rnd * 16807) % 2147483647; return rnd / 2147483647; };
  const hex = (n) => Array.from({ length: n }, () => '0123456789abcdef'[Math.floor(rand() * 16)]).join('');
  const TEMP_SOURCES = [
    // name, owner, total, how many items, days since last change (max)
    ['1opimmzi', 'Visual Studio installer', 4.05 * GB, 1, 120],
    ['VSTelem', 'Visual Studio telemetry', 1.42 * GB, 1, 40],
    ['upd-edge-3f1c', 'Microsoft Edge update', 2.3 * GB, 1, 64],
    ['upd-edge-9a07', 'Microsoft Edge update', 2.1 * GB, 1, 33],
    ['DockerDesktopUpdates', 'Docker Desktop update', 3.6 * GB, 3, 90],
    ['pytest-of-you', 'pytest', 0.9 * GB, 140, 25],
    ['chrome_BITS_12884', 'Google Chrome', 0.35 * GB, 1, 210],
    ['NVIDIA Corporation', 'NVIDIA', 1.1 * GB, 12, 300],
    ['is-K2P1Q.tmp', 'Installer (Inno Setup)', 0.21 * GB, 1, 18],
    ['Discord', 'Discord', 0.18 * GB, 4, 12],
    ['msedge_url_fetcher_5520', 'Microsoft Edge', 0.08 * GB, 1, 9],
  ];
  function buildTempItems(days) {
    rnd = 7;
    const cut = days === 0 ? Infinity : days;
    const out = [];
    for (const [name, owner, total, n, maxAge] of TEMP_SOURCES) {
      if (tempSettings.never.some(p => p.toLowerCase() === (TEMP + '\\' + name).toLowerCase())) continue;
      for (let k = 0; k < n; k++) {
        const ageDays = Math.max(0.5, maxAge * (0.3 + rand() * 0.7));
        if (cut !== Infinity && ageDays < cut) continue;
        const rel = n === 1 ? name : `${name}\\${name.startsWith('pytest') ? 'pytest-' + (2000 + k) : 'part-' + hex(6)}`;
        out.push({ name: rel, top: name, root: 0, owner, size: n === 1 ? Math.round(total) : Math.round(total / n * (0.5 + rand())), files: Math.round(5 + rand() * 4000), newest: now() - ageDays * DAY, is_dir: !name.endsWith('.tmp') });
      }
    }
    // hundreds of loose leftovers (so the list has more than 500 rows)
    for (let k = 0; k < 470; k++) {
      const ageDays = 1 + rand() * 400;
      if (cut !== Infinity && ageDays < cut) continue;
      const kind = rand();
      const name = kind < 0.4 ? `tmp${hex(4).toUpperCase()}.tmp` : kind < 0.7 ? `wct${hex(4).toUpperCase()}.tmp` : kind < 0.9 ? `${hex(8)}-${hex(4)}.log` : `{${hex(8)}-${hex(4)}}`;
      out.push({ name, top: name, root: 0, owner: kind < 0.4 ? 'Temporary file' : kind < 0.7 ? 'Windows' : '', size: Math.round(rand() * rand() * 60 * MB), files: kind < 0.9 ? 1 : Math.round(rand() * 30), newest: now() - ageDays * DAY, is_dir: kind >= 0.9 });
    }
    out.sort((a, b) => b.size - a.size);
    out.forEach((it, i) => { it.id = i + 1; });
    return out;
  }
  function tempPlanDict(days, createdAt) {
    const items = tempAll;
    const shown = items.slice(0, 500), rest = items.slice(500);
    const old = items.reduce((a, x) => a + x.size, 0);
    const neverBytes = tempSettings.never.length ? 4.05 * GB : 0;
    const src = {};
    items.forEach(it => { const s = src[it.top] || (src[it.top] = { name: it.top, owner: it.owner, size: 0, old_bytes: 0, items: 0 }); s.old_bytes += it.size; s.size += it.size; s.items++; });
    return {
      has_plan: true, earlier: false, created_at: createdAt, days, cutoff: days ? now() - days * DAY : now() + 60, roots: [TEMP], seconds: 4.2, cancelled: false,
      totals: { total_bytes: old + 4.9 * GB + 0.3 * GB + neverBytes, total_files: 757384, old_bytes: old, new_bytes: days === 0 ? 0 : 4.9 * GB,
        in_use_bytes: 0.3 * GB, never_bytes: neverBytes, items: items.length, links: 2, errors: 0, truncated: 0 },
      sources: Object.values(src).filter(s => s.old_bytes).sort((a, b) => b.old_bytes - a.old_bytes).slice(0, 12),
      items: shown.map(x => ({ ...x })), more: rest.length, more_bytes: rest.reduce((a, x) => a + x.size, 0), more_ids: rest.map(x => x.id),
      in_use: [
        { name: 'claude', why: 'node.exe has files open here', size: 0.21 * GB },
        { name: 'Discord\\cache_data', why: 'Discord.exe is running', size: 0.06 * GB },
        { name: 'MicrosoftEdgeDownloads\\8c2f', why: 'msedge.exe has files open here', size: 0.03 * GB },
      ],
    };
  }
  const tempScanTick = () => {
    if (!tempScan || tempScan.finished) return;
    const r = tempScan;
    const n = 6526;
    const frac = (Date.now() - r.start) / 4000;
    const i = Math.min(n, Math.floor(frac * n) + 1);
    const names = TEMP_SOURCES.map(x => x[0]);
    tempScanLast = { ...tempScanLast, i, n, current_name: names[i % names.length] };
    if (frac >= 1 || r.cancelled) {
      r.finished = true;
      if (!r.cancelled) {
        tempAll = buildTempItems(r.days);
        tempPlan = tempPlanDict(r.days, now());
      }
      tempScanLast = { ...tempScanLast, running: false, done: true, cancelled: !!r.cancelled,
        result: { items: tempAll.length, old_bytes: tempAll.reduce((a, x) => a + x.size, 0), seconds: 4 } };
    }
  };
  const tempCleanTick = () => {
    if (!tempClean || tempClean.finished) return;
    const r = tempClean;
    if (r.waiting) return;                         // waiting for the overflow answer
    const frac = (Date.now() - r.start) / 3500;
    const i = Math.min(r.items.length, Math.floor(frac * r.items.length) + 1);
    tempCleanLast = { ...tempCleanLast, i, n: r.items.length, current_name: (r.items[i - 1] || {}).name || '' };
    if (frac >= 1 || r.cancelled) {
      r.finished = true;
      const done = r.cancelled ? r.items.slice(0, Math.max(0, i - 1)) : r.items;
      const locked = done.filter(x => x.top === 'Discord');
      const gone = done.filter(x => x.top !== 'Discord');
      const removed = gone.reduce((a, x) => a + x.size, 0);
      let recycled = 0, deleted = gone.length;
      let freed = removed;
      if (r.dest === 'recycle') {
        const fits = Math.min(removed, BIN_CAP);
        recycled = gone.length; deleted = 0; freed = removed - fits;
        if (fits) bin.push({ id: nextBatch++, label: 'Old temporary files', started_at: now(), items: gone.length, bytes: fits });
      }
      freeBytes += freed;
      const ids = new Set(gone.map(x => x.id));
      tempAll = tempAll.filter(x => !ids.has(x.id));
      tempPlan = { ...tempPlanDict(tempPlan.days, tempPlan.created_at) };
      tempCleanLast = { ...tempCleanLast, running: false, done: true, overflow: null,
        result: { message: `Deleted ${(removed / GB).toFixed(1)} GB.`, bytes_freed: freed, free_after: freeBytes, bytes_removed: removed, destination: r.dest,
          batch_id: 77, deleted, recycled, partial: 0, skipped_count: locked.length,
          skipped: locked.map(x => ({ name: x.name, why: 'in use — Discord.exe has files open here' })), locked_files: locked.length ? 3 : 0,
          cancelled: !!r.cancelled, declined: false } };
    }
  };

  const OLLAMA = [
    { name: 'qwen2.5vl:3b', size: 3.2 * GB, detail: 'used by the Screenshot Analyzer' },
    { name: 'qwen2.5:7b', size: 4.7 * GB, detail: 'used by the assistant' },
    { name: 'llama3.1:8b', size: 4.9 * GB, detail: '' },
    { name: 'qwen2.5:3b', size: 1.9 * GB, detail: '' },
  ];
  let caches = [
    { tool: 'npm', label: 'npm cache', available: true, size: 5.0 * GB, path: H + '\\AppData\\Local\\npm-cache', command: 'npm.cmd cache clean --force', hint: '', note: '', items: null, options: {} },
    { tool: 'pip', label: 'pip cache (Python 3.14)', available: true, size: 0.5 * GB, path: H + '\\AppData\\Local\\pip\\cache', command: 'py -m pip cache purge', hint: '', note: '', items: null, options: {} },
    { tool: 'nuget', label: 'NuGet cache', available: true, size: 0.3 * GB, path: H + '\\.nuget\\packages', command: 'dotnet nuget locals all --clear', hint: '', note: 'Close Visual Studio and running builds first.', items: null, options: {} },
    { tool: 'docker', label: 'Docker', available: true, size: 5.2 * GB, path: H + '\\AppData\\Local\\Docker\\wsl\\disk\\docker_data.vhdx', command: 'docker system prune -f',
      hint: 'The WSL disk file (docker_data.vhdx) doesn\'t shrink by itself after a prune. To give the space back: Docker Desktop → Troubleshoot → Clean / Purge data.',
      note: 'Stopped containers, unused networks and build cache.', items: null, options: { all: 'Also remove unused images and volumes (-a --volumes)' } },
    { tool: 'ollama', label: 'Ollama models', available: true, size: OLLAMA.reduce((a, m) => a + m.size, 0), path: H + '\\.ollama\\models', command: '', hint: '', note: 'Tick the models to remove; you can pull them again later.', items: OLLAMA.map(m => ({ ...m })), options: {} },
    { tool: 'gradle', label: 'Gradle caches', available: false, size: 0, path: '', command: '', hint: '', note: '', items: null, options: {} },
    { tool: 'pnpm', label: 'pnpm store', available: false, size: 0, path: '', command: '', hint: '', note: '', items: null, options: {} },
    { tool: 'yarn', label: 'Yarn cache', available: false, size: 0, path: '', command: '', hint: '', note: '', items: null, options: {} },
    { tool: 'huggingface', label: 'Hugging Face models', available: false, size: 0, path: '', command: '', hint: '', note: '', items: null, options: {} },
  ];
  let cachesListed = false;
  let cacheJob = null, cacheLast = { running: false, tool: null, overflow: null, done: false, error: null, started_at: null, result: null };
  const cacheCheck = (tool, options, items) => {
    const c = caches.find(x => x.tool === tool);
    if (!c) return { error: `Linis doesn't know a cache called '${tool}'. Nothing was changed.` };
    if (!c.available) return { error: `${c.label} isn't installed on this laptop. Nothing was changed.` };
    for (const k of Object.keys(options || {})) if (!(k in c.options)) return { error: `Unknown option '${k}' for ${c.label}. Nothing was changed.` };
    if (c.items) {
      if (!items || !items.length) return { error: 'Tick at least one model to remove. Nothing was changed.' };
      const bad = items.find(n => !c.items.some(i => i.name === n));
      if (bad) return { error: `'${bad}' isn't in the list for ${c.label}. Nothing was changed.` };
    }
    let cmds;
    if (tool === 'ollama') cmds = items.map(n => `ollama rm ${n}`);
    else if (tool === 'docker') cmds = [c.command + (options && options.all ? ' -a --volumes' : '')];
    else if (tool === 'pip') cmds = ['py -m pip cache purge'];
    else cmds = [c.command];
    const picked = c.items ? c.items.filter(i => items.includes(i.name)) : [];
    return { c, cmds, picked };
  };
  const cacheTick = () => {
    if (!cacheJob || cacheJob.finished) return;
    const r = cacheJob;
    if ((Date.now() - r.start) / 3000 < 1) return;
    r.finished = true;
    const c = caches.find(x => x.tool === r.tool);
    let freed;
    if (c.items) {
      freed = c.items.filter(i => r.items.includes(i.name)).reduce((a, i) => a + i.size, 0);
      c.items = c.items.filter(i => !r.items.includes(i.name));
      c.size -= freed;
    } else {
      freed = r.tool === 'docker' && !(r.options && r.options.all) ? 1.6 * GB : c.size * 0.96;
      c.size -= freed;
    }
    freeBytes += freed;
    const partial = r.tool === 'nuget';
    cacheLast = { ...cacheLast, running: false, done: true, result: { tool: r.tool, ok: true, partial,
      message: partial ? 'NuGet cleared most of its cache, but some files were in use (a build may be running).' : c.items ? `Removed ${r.items.join(', ')}.` : `Cleared the ${c.label} cache.`,
      bytes_freed: freed, output: 'done' } };
  };

  // ---------------------------------------------------------------- big hidden files (made up, like this laptop)
  const BATTERY = 'If your battery runs out during sleep, unsaved work is lost.';
  const NOSTOP = 'Can\'t be stopped once started.';
  const act = (id, label, command, extra = {}) => ({ id, label, command, frees_estimate: null, admin: true, undo: '', needs_free: null, stoppable: false, options: {}, blocked: null, ...extra });
  const opener = (id, label, command) => act(id, label, command, { admin: false, stoppable: true });
  const dockerDisk = H + '\\AppData\\Local\\Docker\\wsl\\disk\\docker_data.vhdx';
  const ubuntuDisk = H + '\\AppData\\Local\\Packages\\CanonicalGroupLimited.Ubuntu_79rhkp1fndgsc\\LocalState\\ext4.vhdx';
  const dsDisk = H + '\\AppData\\Local\\Docker\\wsl\\main\\ext4.vhdx';
  const diskpart = (p) => `diskpart /s "<script: select vdisk file=\\"${p}\\" / attach vdisk readonly / compact vdisk / detach vdisk>"`;
  const vhdxRow = (id, name, path, sz, docker, opts) => ({
    key: `vhdx:${id}`, name: `${name} disk`, path, size: sz,
    what: 'A virtual disk that grows as Linux/Docker writes files and never shrinks by itself.',
    tradeoff: `${NOSTOP} Don't start Docker/WSL until this finishes.`, in_use: null,
    actions: [act('compact_vhdx', 'Compact the disk', diskpart(path), { undo: 'Nothing to undo: compacting only gives back unused space.', options: opts || {} })],
    note: docker ? 'Clear Docker in Caches first (docker system prune) so there is space to give back.' : 'Delete what you don\'t need inside Linux first so there is space to give back.',
  });
  let hibState = 'full';
  const hidden = {
    hib: 9.5 * GB,
    disks: { 'docker-data': 5.1 * GB, ubuntu: 1.6 * GB, 'docker-desktop': 96 * MB },
    updates: 881.7 * MB,
  };
  const hiddenRows = () => {
    const off = `Hibernate and Fast Startup are turned off, so starting the laptop takes a little longer. ${BATTERY}`;
    const red = `Fast Startup stays; the Hibernate option goes away. ${BATTERY}`;
    let hib;
    if (hibState === 'full') hib = { size: hidden.hib, what: 'Windows\' hibernation file: what\'s in memory is saved here for Hibernate and Fast Startup.', tradeoff: `Off: ${off} Reduced: ${red}`,
      actions: [act('hibernate_off', 'Turn off hibernation', 'powercfg /h off', { frees_estimate: hidden.hib, undo: 'linis system hibernate on' }),
        act('hibernate_reduced', 'Make it smaller (reduced)', 'powercfg /h /type reduced', { frees_estimate: hidden.hib / 2, undo: 'linis system hibernate on' })] };
    else if (hibState === 'reduced') hib = { size: hidden.hib, what: 'Windows\' hibernation file (reduced: Fast Startup only).', tradeoff: `Off: ${off}`,
      actions: [act('hibernate_off', 'Turn off hibernation', 'powercfg /h off', { frees_estimate: hidden.hib, undo: 'linis system hibernate reduced' }),
        act('hibernate_on', 'Turn full hibernation back on', 'powercfg /h /type full', { undo: 'linis system hibernate reduced', needs_free: 4.8 * GB })] };
    else hib = { size: 0, what: 'Hibernation is off, so there is no hibernation file.', tradeoff: 'Turning it on uses space on C: again.',
      actions: [act('hibernate_on', 'Turn hibernation back on', 'powercfg /h on ; powercfg /h /type full', { undo: 'linis system hibernate off', needs_free: 9.5 * GB, blocked: freeBytes < 9.5 * GB ? `needs ~9.5 GB free on C: (only ${(freeBytes / GB).toFixed(1)} GB free)` : null }),
        act('hibernate_reduced', 'Turn on Fast Startup only (reduced)', 'powercfg /h on ; powercfg /h /type reduced', { undo: 'linis system hibernate off', needs_free: 4.8 * GB })] };
    return [
      { key: 'hibernation', name: 'Hibernation file', path: 'C:\\hiberfil.sys', in_use: null, note: `Hibernation is ${hibState}.`, ...hib },
      { key: 'pagefile', name: 'Page file', path: 'C:\\pagefile.sys', size: 9.0 * GB, what: 'Windows uses it as extra memory when RAM is full.',
        tradeoff: 'Linis never changes it: Windows needs it, and apps can crash without it.', in_use: null, actions: [], note: '' },
      vhdxRow('docker-data', 'Docker Desktop data', dockerDisk, hidden.disks['docker-data'], true),
      vhdxRow('ubuntu', 'Ubuntu', ubuntuDisk, hidden.disks.ubuntu, false, { trim: 'Trim first (fstrim inside Linux, then shut WSL down): usually frees more', sparse: 'Auto-shrink from now on (wsl --manage --set-sparse true)' }),
      vhdxRow('docker-desktop', 'docker-desktop', dsDisk, hidden.disks['docker-desktop'], true),
      { key: 'update_downloads', name: 'Windows Update downloads', path: 'C:\\Windows\\SoftwareDistribution\\Download', size: hidden.updates, what: 'Update files Windows already downloaded.',
        tradeoff: 'Windows cleans these itself; its Temporary files page lets you do it now.', in_use: null, note: '',
        actions: [opener('open_storage_settings', 'Open Windows\' Temporary files page', 'ms-settings:storagepolicies')] },
      { key: 'component_store', name: 'Windows component store (WinSxS)', path: null, size: null, what: 'Older copies of Windows components kept after updates.',
        tradeoff: `Old updates can't be uninstalled afterwards. Takes several minutes. ${NOSTOP}`, in_use: null, note: '',
        actions: [act('component_cleanup', 'Clean up old components', 'dism.exe /Online /Cleanup-Image /StartComponentCleanup', { undo: 'Can\'t be undone (old updates can no longer be removed).' })] },
      { key: 'reserved_storage', name: 'Reserved storage', path: null, size: null, what: 'Space Windows keeps aside so updates always have room (often about 7 GB).',
        tradeoff: 'Off: updates may fail when C: is nearly full.', in_use: null, note: 'Linis checks the current state first (DISM /Get-ReservedStorageState).',
        actions: [act('reserved_off', 'Turn reserved storage off', 'dism.exe /Online /Set-ReservedStorageState /State:Disabled', { undo: 'linis system reserved on' }),
          act('reserved_on', 'Turn reserved storage on', 'dism.exe /Online /Set-ReservedStorageState /State:Enabled', { undo: 'linis system reserved off' })] },
      { key: 'restore_points', name: 'Restore points', path: null, size: null, what: 'Snapshots Windows keeps so you can roll the system back.',
        tradeoff: 'Linis only measures them; change them in System Protection.', in_use: null, note: '',
        actions: [act('measure_restore_points', 'Measure (admin, read-only)', 'vssadmin list shadowstorage', { undo: 'Nothing changes.' }),
          opener('open_system_protection', 'Open System Protection', 'SystemPropertiesProtection.exe')] },
      { key: 'delivery_opt', name: 'Delivery Optimization cache', path: null, size: null, what: 'Update pieces Windows shares with other PCs.',
        tradeoff: 'Windows downloads them again if it needs them.', in_use: null, note: '',
        actions: [act('clear_delivery_opt', 'Clear it', 'powershell -NoProfile -Command Delete-DeliveryOptimizationCache -Force', { undo: 'Nothing to undo; Windows refills it as needed.' })] },
    ];
  };
  const hiddenTotal = () => hiddenRows().filter(r => r.key !== 'pagefile' && r.key !== 'update_downloads' && r.actions.some(a => a.admin)).reduce((a, r) => a + (r.size || 0), 0);
  const hrBlank = { running: false, key: null, action: null, label: null, command: null, phase: null, still_running: false, elapsed: 0, started_at: null, done: false, result: null, error: null };
  let hrJob = null, hrLast = { ...hrBlank };
  const hiddenTick = () => {
    if (!hrJob || hrJob.finished) return;
    const j = hrJob, el = (Date.now() - j.start) / 1000;
    const quick = !ADMIN.has(j.action);
    if (!quick && el < 5) {
      hrLast = { ...hrLast, elapsed: Math.round(el * 10) / 10, still_running: el > 2.5,
        phase: el < 1 ? 'waiting for Windows\' admin prompt' : j.action === 'compact_vhdx' ? (j.options.trim && el < 2 ? 'trimming inside Linux' : 'compacting (can\'t be stopped)') : j.action === 'component_cleanup' ? 'cleaning up Windows components (can\'t be stopped)' : j.action.startsWith('hibernate') ? 'powercfg' : 'working' };
      return;
    }
    j.finished = true;
    let freed = 0, before = null, after = null, msg = 'Done.', out = '';
    if (j.action === 'hibernate_off') { before = hidden.hib; after = 0; freed = hidden.hib; hibState = 'off'; msg = 'Hibernation turned off.'; out = '> powercfg /h off\n'; }
    else if (j.action === 'hibernate_reduced') { before = hibState === 'off' ? 0 : hidden.hib; hidden.hib = 4.8 * GB; after = hidden.hib; freed = Math.max(0, before - after); hibState = 'reduced'; msg = 'Hibernation file made smaller.'; out = '> powercfg /h /type reduced\n'; }
    else if (j.action === 'hibernate_on') { before = hibState === 'off' ? 0 : hidden.hib; hidden.hib = 9.5 * GB; after = hidden.hib; hibState = 'full'; msg = 'Hibernation turned on.'; out = '> powercfg /h /type full\n'; }
    else if (j.action === 'compact_vhdx') {
      const id = j.key.slice(5);
      before = hidden.disks[id];
      const gain = id === 'docker-data' ? 2.3 * GB : id === 'ubuntu' ? (j.options.trim ? 0.7 * GB : 0.3 * GB) : 40 * MB;
      after = before - gain; hidden.disks[id] = after; freed = gain;
      msg = gain < 100 * MB ? `Compacted, but under 100 MB was freed (${Math.round(gain / MB)}.0 MB). Delete files inside Linux/Docker first, or use Trim first.`
        : `Compacted: ${(before / GB).toFixed(1)} GB → ${(after / GB).toFixed(1)} GB. Freed ${(gain / GB).toFixed(1)} GB.`;
      out = (j.options.trim ? '> wsl -d Ubuntu -u root fstrim -av\n/: 1.1 GiB (1181116416 bytes) trimmed on /dev/sdc\n\n> wsl --shutdown\n\n' : '') +
        `> diskpart /s system-compact.diskpart.txt\nMicrosoft DiskPart version 10.0.26100.1\n\nDiskPart successfully selected the virtual disk file.\n  100 percent completed\nDiskPart successfully attached the virtual disk file.\n  100 percent completed\nDiskPart successfully compacted the virtual disk file.\nDiskPart successfully detached the virtual disk file.` +
        (j.options.sparse ? '\n\n> wsl --manage Ubuntu --set-sparse true\nThe operation completed successfully.' : '');
    } else if (j.action === 'component_cleanup') { freed = 1.2 * GB; msg = 'Windows components cleaned up.'; out = '> dism.exe /Online /Cleanup-Image /StartComponentCleanup\n\nDeployment Image Servicing and Management tool\nVersion: 10.0.26100.1\n\nImage Version: 10.0.26300.1\n\n[==========================100.0%==========================]\nThe operation completed successfully.'; }
    else if (j.action === 'measure_restore_points') { msg = 'Measured — see the output below (Windows\' own wording).'; out = '> vssadmin list shadowstorage\nShadow Copy Storage association\n   For volume: (C:)\\\\?\\Volume{…}\\\n   Used Shadow Copy Storage space: 2.31 GB (0%)\n   Allocated Shadow Copy Storage space: 2.66 GB (0%)\n   Maximum Shadow Copy Storage space: 4.76 GB (1%)'; }
    else if (j.action === 'clear_delivery_opt') { freed = 312 * MB; msg = 'Delivery Optimization cache cleared.'; out = '> powershell -NoProfile -NonInteractive -Command "Delete-DeliveryOptimizationCache -Force"\n'; }
    else if (j.action === 'reserved_off') { freed = 6.9 * GB; msg = 'Reserved storage turned off.'; out = '> dism.exe /Online /Get-ReservedStorageState\nReserved storage is enabled.\n\n> dism.exe /Online /Set-ReservedStorageState /State:Disabled\nThe operation completed successfully.'; }
    else if (j.action === 'reserved_on') { msg = 'Reserved storage turned on.'; out = '> dism.exe /Online /Set-ReservedStorageState /State:Enabled\nThe operation completed successfully.'; }
    else if (j.action === 'wsl_shutdown') { msg = 'WSL was shut down.'; }
    else if (j.action.startsWith('open_')) { msg = `Opened ${j.command}.`; }
    freeBytes += freed;
    if (freed && j.action !== 'compact_vhdx' && j.action !== 'reserved_on') msg = msg.replace(/\.$/, '') + `. Freed ${(freed / GB).toFixed(1)} GB (C: now ${(freeBytes / GB).toFixed(1)} GB free).`;
    hrLast = { ...hrLast, running: false, done: true, phase: 'done', elapsed: 0, result: { ok: true, message: msg, size_before: before, size_after: after, freed, free_after: freeBytes, output_tail: out, skipped: false } };
  };
  const ADMIN = new Set(['hibernate_off', 'hibernate_reduced', 'hibernate_on', 'compact_vhdx', 'component_cleanup', 'reserved_off', 'reserved_on', 'measure_restore_points', 'clear_delivery_opt']);
  const hiddenPreflight = () => ({ ok: true, warning: null, block: null });

  let startupOn = false;
  let uiPrefs = {};   // window look settings; kept for the tab in sessionStorage so a reload keeps the mascot place
  try { uiPrefs = JSON.parse(sessionStorage.getItem('linis-mock-ui') || '{}'); } catch (e) { uiPrefs = {}; }
  let mockChat = { running: false, partial: '', reply: null };
  const api = {
    async setup_check() {
      await wait(400);
      const items = [
        { key: 'ollama', name: 'Ollama (local AI)', ok: true, detail: 'Running, version 0.40.21.', fix: '' },
        { key: 'chat_model', name: 'Chat model', ok: true, detail: 'qwen2.5:7b is installed.', fix: '' },
        { key: 'vision_model', name: 'Screenshot model', ok: false, detail: 'Screenshots get only their text read, without a picture description.', fix: 'ollama pull qwen2.5vl:3b' },
        { key: 'ocr', name: 'Windows text recognition', ok: true, detail: 'Available (offline).', fix: '' },
        { key: 'pillow', name: 'Image tools', ok: true, detail: 'Ready.', fix: '' },
      ];
      return { ok: items.every(i => i.ok), items };
    },
    async ui_prefs() { await wait(20); return JSON.parse(JSON.stringify(uiPrefs)); },
    async ui_prefs_set(p) {
      await wait(20);
      const m = p && p.mascot;
      const theme = p && (p.theme === 'green' || p.theme === 'mono') ? p.theme : null;
      const spot = m && m.x >= 0 && m.x <= 1 && m.y >= 0 && m.y <= 1;
      const seen = p && p.quick_chat_seen === true;
      const auto = p && typeof p.screens_auto === 'boolean';
      if (!spot && !theme && !seen && !auto) return { error: 'Nothing to save.' };
      if (seen) uiPrefs.quick_chat_seen = true;
      if (auto) uiPrefs.screens_auto = p.screens_auto;
      if (spot) uiPrefs.mascot = { x: m.x, y: m.y };
      if (theme) uiPrefs.theme = theme;
      try { sessionStorage.setItem('linis-mock-ui', JSON.stringify(uiPrefs)); } catch (e) { /* preview only */ }
      return JSON.parse(JSON.stringify(uiPrefs));
    },
    async startup_status() { await wait(80); return { enabled: startupOn, current: startupOn, note: '' }; },
    async startup_set(on) { await wait(150); startupOn = !!on; return { enabled: startupOn, current: startupOn, note: '' }; },
    // ---- temporary files
    async temp_scan_result() { await wait(150); tempScanTick(); return tempPlan ? { ...tempPlan, items: tempPlan.items.map(x => ({ ...x })) } : { has_plan: false }; },
    async temp_scan_start(days) {
      await wait(100);
      tempScanTick(); tempCleanTick();
      if (tempScan && !tempScan.finished) return { error: 'Temporary files are being scanned. Wait for it to finish, or press Cancel.' };
      if (tempClean && !tempClean.finished) return { error: 'Temporary files are being cleaned. Wait for it to finish, or press Cancel.' };
      const d = days === null || days === undefined ? tempSettings.older_days : Number(days);
      if (![1, 3, 7, 30, 0].includes(d)) return { error: 'Pick 1, 3, 7 or 30 days, or everything not in use.' };
      tempScan = { start: Date.now(), days: d, cancelled: false, finished: false };
      tempScanLast = { running: true, i: 0, n: 0, current_name: '', done: false, cancelled: false, error: null, started_at: now(), result: null };
      return { started: true, days: d };
    },
    async temp_scan_progress() { await wait(40); tempScanTick(); return { ...tempScanLast }; },
    async temp_scan_cancel() { await wait(50); const running = !!(tempScan && !tempScan.finished); if (running) tempScan.cancelled = true; return { ok: true, running }; },
    async temp_clean_start(ids, destination) {
      await wait(200);
      if (!Array.isArray(ids)) return { error: 'Pick the items to clean from the list. Nothing was deleted.' };
      if (!['permanent', 'recycle'].includes(destination)) return { error: 'Pick where the files go: Delete permanently or Recycle Bin. Nothing was deleted.' };
      tempScanTick(); tempCleanTick();
      if ((tempScan && !tempScan.finished) || (tempClean && !tempClean.finished)) return { error: 'Temporary files are being scanned or cleaned. Wait for it to finish.' };
      if (!tempPlan) return { error: 'Scan the temporary files first. Nothing was deleted.' };
      const want = new Set(ids.filter(x => Number.isInteger(x)));
      const items = tempAll.filter(x => want.has(x.id));
      if (!items.length) return { error: 'Nothing selected from the current list. Nothing was deleted.' };
      const bytes = items.reduce((a, x) => a + x.size, 0);
      tempClean = { start: Date.now(), items, dest: destination, cancelled: false, finished: false, waiting: false };
      tempCleanLast = { running: true, i: 0, n: items.length, current_name: '', overflow: null, done: false, error: null, started_at: now(), result: null };
      if (destination === 'recycle' && bytes > BIN_CAP) {
        tempClean.waiting = true;
        tempCleanLast.overflow = bytes - BIN_CAP;
      }
      return { started: true, items: items.length, bytes, destination };
    },
    async temp_clean_progress() { await wait(40); tempCleanTick(); return { ...tempCleanLast }; },
    async temp_clean_cancel() {
      await wait(50);
      const running = !!(tempClean && !tempClean.finished);
      if (running) {
        tempClean.cancelled = true;
        if (tempClean.waiting) { tempClean.waiting = false; tempClean.items = []; tempCleanLast.overflow = null; }
      }
      return { ok: true, running };
    },
    async temp_overflow_answer(yes) {
      await wait(80);
      if (!tempClean || !tempClean.waiting) return { error: 'Linis isn\'t waiting for an answer any more.' };
      tempClean.waiting = false;
      tempCleanLast.overflow = null;
      if (yes !== true) {
        tempClean.finished = true;
        tempCleanLast = { ...tempCleanLast, running: false, done: true, result: { message: 'Nothing was deleted.', bytes_freed: 0, free_after: freeBytes, bytes_removed: 0,
          destination: 'recycle', batch_id: 78, deleted: 0, recycled: 0, partial: 0, skipped_count: tempClean.items.length, skipped: [], locked_files: 0, cancelled: false, declined: true } };
      } else tempClean.start = Date.now();
      return { ok: true };
    },
    async temp_settings_get() { await wait(120); return { ...tempSettings, never: tempSettings.never.slice(), auto_enabled: tempSettings.auto === 'weekly', day_choices: [1, 3, 7, 30, 0], destinations: ['permanent', 'recycle'], windows_temp: 'C:\\Windows\\Temp' }; },
    async temp_settings_set(key, value) {
      await wait(150);
      if (key === 'older_days') { if (![1, 3, 7, 30, 0].includes(Number(value)) || typeof value === 'boolean') return { error: 'older_days must be one of 1, 3, 7, 30, or 0 (everything not in use)' }; tempSettings.older_days = Number(value); }
      else if (key === 'destination') { if (!['permanent', 'recycle'].includes(value)) return { error: "destination must be 'permanent' or 'recycle'" }; tempSettings.destination = value; }
      else if (key === 'windows') tempSettings.windows = value === true;
      else if (key === 'auto') { if (!['off', 'weekly'].includes(value)) return { error: "auto must be 'off' or 'weekly'" }; tempSettings.auto = value; }
      else return { error: `Unknown setting '${key}'.` };
      return api.temp_settings_get();
    },
    async temp_never_add(id) {
      await wait(200);
      const it = tempAll.find(x => x.id === id);
      if (!it) return { error: 'That item isn\'t in the current list any more. Scan again.' };
      const folder = TEMP + '\\' + it.top;
      if (!tempSettings.never.includes(folder)) tempSettings.never.push(folder);
      const out = tempAll.filter(x => x.top === it.top);
      tempAll = tempAll.filter(x => x.top !== it.top);
      const bytes = out.reduce((a, x) => a + x.size, 0);
      tempPlan = tempPlanDict(tempPlan.days, tempPlan.created_at);
      tempPlan.totals.never_bytes = bytes + (tempPlan.totals.never_bytes || 0);
      return { ok: true, name: it.top, removed: out.length, bytes };
    },
    async temp_never_remove(index) {
      await wait(150);
      if (!Number.isInteger(index) || index < 0 || index >= tempSettings.never.length) return { error: 'That folder isn\'t in the Never touch list.' };
      tempSettings.never.splice(index, 1);
      return api.temp_settings_get();
    },
    // ---- developer caches
    async caches_list(refresh) {
      await wait(refresh || !cachesListed ? 1500 : 150);
      cachesListed = true;
      return { caches: caches.map(c => ({ ...c, items: c.items ? c.items.map(i => ({ ...i })) : null, options: { ...c.options } })), measured_at: now(),
        total: caches.filter(c => c.available).reduce((a, c) => a + c.size, 0) };
    },
    async caches_commands(tool, options, items) {
      await wait(120);
      const r = cacheCheck(tool, options, items);
      if (r.error) return r;
      return { tool, label: r.c.label, commands: r.cmds, items: r.picked, bytes: r.c.items ? r.picked.reduce((a, i) => a + i.size, 0) : r.c.size };
    },
    async caches_clear(tool, options, items) {
      await wait(150);
      const r = cacheCheck(tool, options, items);
      if (r.error) return r;
      cacheTick();
      if (cacheJob && !cacheJob.finished) return { error: 'A cache is being cleared. Wait for it to finish.' };
      cacheJob = { start: Date.now(), tool, options: options || {}, items: items || [], finished: false };
      cacheLast = { running: true, tool, overflow: null, done: false, error: null, started_at: now(), result: null };
      return { started: true, tool, commands: r.cmds };
    },
    async caches_progress() { await wait(40); cacheTick(); return { ...cacheLast }; },
    async caches_overflow_answer() { await wait(50); return { error: 'Linis isn\'t waiting for an answer any more.' }; },
    // ---- big hidden files
    async hidden_list(refresh) {
      await wait(refresh ? 700 : 250);
      hiddenTick();
      return { items: JSON.parse(JSON.stringify(hiddenRows())), total: hiddenTotal(), preflight: hiddenPreflight(), running: !!(hrJob && !hrJob.finished), measured_at: now() };
    },
    async hidden_run(key, action, options) {
      await wait(150);
      hiddenTick();
      if (typeof key !== 'string' || typeof action !== 'string') return { error: 'Linis doesn\'t know that action. Nothing was changed.' };
      const row = hiddenRows().find(r => r.key === key);
      if (!row) return { error: 'Unknown item. Nothing was changed.' };
      const a = row.actions.find(x => x.id === action);
      if (!a) return { error: '\'' + action + '\' isn\'t available for ' + row.name + ' right now. Nothing was changed.' };
      const opts = options || {};
      for (const k of Object.keys(opts)) if (!(k in a.options)) return { error: 'Unknown option: ' + k + ' Nothing was changed.' };
      if (a.blocked) return { error: a.blocked + ' Nothing was changed.' };
      if (hrJob && !hrJob.finished) return { error: 'Another Windows change is still running. Wait for it to finish.' };
      let command = a.command;
      if (action === 'compact_vhdx' && opts.trim) command = 'wsl -d Ubuntu -u root fstrim -av ; wsl --shutdown ; ' + command;
      if (action === 'compact_vhdx' && opts.sparse) command += ' ; wsl --manage Ubuntu --set-sparse true';
      hrJob = { start: Date.now(), key, action, options: opts, command, finished: false };
      hrLast = { ...hrBlank, running: true, key, action, label: a.label, command, started_at: now(), phase: a.admin ? 'waiting for Windows\' admin prompt' : 'starting' };
      return { started: true, command, key, action };
    },
    async hidden_progress() { await wait(40); hiddenTick(); return { ...hrLast, result: hrLast.result ? { ...hrLast.result } : null }; },
    async overview() {
      const diskInfo = () => {
        const total = 476 * GB, used = total - freeBytes;
        const g = [['files', 'Your files', 'Videos, downloads, documents and more', 142 * GB, H],
          ['apps', 'Apps', 'Installed programs and their shared data', 96 * GB, 'C:\\Program Files'],
          ['windows', 'Windows', 'System files. Leave them alone.', 38 * GB, 'C:\\Windows'],
          ['appdata', 'App data & caches', 'Settings, caches and saved data of your apps', 61 * GB, H + '\\AppData'],
          ['other', 'Other folders', 'Other folders in the drive\'s root', 9 * GB, null]]
          .map(([key, label, hint, bytes, path]) => ({ key, label, hint, bytes, path }));
        const rest = used - g.reduce((a, x) => a + x.bytes, 0);
        if (rest > 0) g.push({ key: 'hidden', label: 'System & hidden', hint: 'Hibernation and page files, restore points', bytes: rest, path: null });
        return { drive: 'C:', total, free: freeBytes, used, breakdown: g.sort((a, b) => b.bytes - a.bytes), measured_at: now() - 3600 * 5 };
      };
      await wait(200);
      const by = { high: { count: 0, bytes: 0 }, medium: { count: 0, bytes: 0 }, low: { count: 0, bytes: 0 } };
      suggestions.forEach(s => { by[s.confidence].count++; by[s.confidence].bytes += s.size; });
      const t = suggestions.filter(s => s.marked && s.checked);
      return {
        version: '0.7.0', disk: diskInfo(),
        last_scan: { when: now() - 86400 * 2 - 3000, files: 184233 },
        suggestions: by, ticked: { count: t.length, bytes: t.reduce((a, s) => a + s.size, 0) },
        bin: { linis_bytes: bin.reduce((a, b) => a + b.bytes, 0), batches: bin.length },
        top_apps: apps.filter(a => !a.protected).sort((a, b) => b.total - a.total).slice(0, 5).map(a => ({ name: a.name, total: a.total, can_uninstall: a.can_uninstall, icon: fakeIcon(a.name) })),
        top_folders: [
          { path: H + '\\Videos', size: 61 * GB, hint: 'Your videos' },
          { path: 'C:\\Program Files (x86)\\Steam\\steamapps', size: 40.2 * GB, hint: 'Steam games' },
          { path: H + '\\Downloads', size: 18.7 * GB, hint: 'Downloads — installers pile up here' },
          { path: H + '\\AppData\\Local\\CapCut', size: 5.2 * GB, hint: 'CapCut data and cache' },
          { path: 'C:\\Windows\\SoftwareDistribution', size: 3.1 * GB, hint: 'Windows Update files' },
        ].map(f => ({ ...f, icon: fakeIcon(f.path.split('\\').pop(), true) })),
        screens: (({ analyzed, total, suggested, suggested_bytes }) => ({ analyzed, total, suggested, suggested_bytes }))(shotsStatus()),
        temp: tempPlan ? { old_bytes: tempPlan.totals.old_bytes, total_bytes: tempPlan.totals.total_bytes, days: tempPlan.days, when: tempPlan.created_at, from: 'plan' }
          : { old_bytes: 0, total_bytes: 0, days: 7, when: null, from: null },
        hidden: { total: hiddenTotal(), items: hiddenRows().length, when: now() },
        caches: cachesListed ? { total: caches.filter(c => c.available).reduce((a, c) => a + c.size, 0), tools: caches.filter(c => c.available && c.size).length, when: now() } : null,
      };
    },
    // ---- screenshots
    async screens_status() { await wait(200); shotsTick(); return { ...shotsStatus(), running: !!(shotsRun && !shotsRun.finished), tags: Object.keys(ART), auto: uiPrefs.screens_auto !== false }; },
    async screens_start(textOnly) {
      await wait(120);
      shotsTick();
      if (shotsRun && !shotsRun.finished) return { error: 'Screenshots are already being analyzed. Wait for it to finish, or press Cancel.' };
      shotsRun = { start: Date.now(), n: pendingShots.length, textOnly: textOnly === true, cancelled: false, finished: false };
      shotsLast = { ...shotsBlank, running: true, text_only: textOnly === true, started_at: now() };
      return { started: true, text_only: textOnly === true };
    },
    async screens_auto() {   // the folder look takes a moment; the waiting ones are analyzed if the switch is on
      await wait(500);
      shotsTick();
      const running = !!(shotsRun && !shotsRun.finished);
      const pending = pendingShots.length, auto = uiPrefs.screens_auto !== false;
      if (running) return { found: 0, pending, started: false, running: true, auto };
      let started = false;
      if (pending && auto) { started = !!(await api.screens_start(false)).started; }
      return { found: pending, pending, folder: H + '\\Pictures\\Screenshots', started, running: started, auto };
    },
    async screens_progress() { await wait(40); shotsTick(); return { ...shotsLast }; },
    async screens_cancel() {
      await wait(60);
      const running = !!(shotsRun && !shotsRun.finished);
      if (running) shotsRun.cancelled = true;
      return { ok: true, running };
    },
    async screens_list(tag, query) {
      await wait(220);
      const t = tag ? String(tag).toLowerCase() : null;
      if (t && !ART[t] && !['suggested', 'kept', 'id_document'].includes(t)) return { error: `Unknown tag '${tag}'.` };
      const words = String(query || '').toLowerCase().split(/[^\w₱]+/).filter(w => w.length > 1);
      let list = shots.slice().sort((a, b) => b.mtime - a.mtime);
      if (words.length) list = list.filter(s => words.every(w => `${s._text} ${s.caption} ${s.tags.join(' ')} ${s.name}`.toLowerCase().includes(w)));
      if (t === 'suggested') list = list.filter(s => sugOf(s.id));
      else if (t === 'kept') list = list.filter(s => s.kept_reason);
      else if (t) list = list.filter(s => s.tags.includes(t));
      const tk = suggestions.filter(s => s.kind === 'screenshot' && s.marked && s.checked);
      return { items: list.map(shotOut), count: list.length, query: String(query || ''), tag: t,
        ticked: { count: tk.length, bytes: tk.reduce((a, s) => a + s.size, 0) } };
    },
    async screens_delete_preview(ids) {
      await wait(300);
      const pick = shots.filter(x => (ids || []).includes(x.id));
      if (!pick.length) return { error: 'No screenshot is selected.' };
      const items = pick.map(x => ({ id: x.id, path: x.path || `C:\\Users\\You\\Pictures\\Screenshots\\${x.name}`, size: x.size, reason: null }));
      return { items, total: items.reduce((a, x) => a + x.size, 0), big_batch: false };
    },
    async screens_delete(ids, confirm) {
      await wait(900);
      if (confirm !== true) return { error: 'Deleting needs your confirmation. Nothing was moved.' };
      const pick = shots.filter(x => (ids || []).includes(x.id));
      if (!pick.length) return { error: 'No screenshot is selected.' };
      const bytes = pick.reduce((a, x) => a + x.size, 0);
      pick.forEach(x => {
        shots.splice(shots.indexOf(x), 1);
        const k = suggestions.findIndex(s => s.id === x.id);
        if (k >= 0) suggestions.splice(k, 1);
      });
      const id = nextBatch++;
      bin.push({ id, label: `Screenshots: ${pick.length} file${pick.length === 1 ? "" : "s"}`, started_at: now(), items: pick.length, bytes });
      return { batch_id: id, recycled: pick.length, bytes, skipped: [], error: null };
    },
    async screens_forget(confirm) {
      await wait(400);
      if (String(confirm || '').trim().toLowerCase() !== 'forget') return { error: 'Type forget to confirm. Nothing was erased.' };
      if (shotsRun && !shotsRun.finished) return { error: 'Screenshots are being analyzed. Cancel that first. Nothing was erased.' };
      const n = shots.length;
      pendingShots.unshift(...shots.splice(0));
      for (let k = suggestions.length - 1; k >= 0; k--) if (suggestions[k].kind === 'screenshot') pendingSug.push(...suggestions.splice(k, 1));
      return { forgotten: n };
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
            { path: H + '\\AppData\\Local\\Docker', size: 5.2 * GB, hint: 'Docker disk images. Run  docker system prune  (or use Docker Desktop > Troubleshoot > Clean).', estimated: false },
          ] },
          { title: 'Windows (C:\\)', path: 'C:\\', total: 18.5 * GB, rows: [
            { path: 'C:\\hiberfil.sys', size: 9.5 * GB, hint: 'Hibernation file. Turn hibernation off or make it smaller in Big hidden files (linis system).', estimated: false },
            { path: 'C:\\pagefile.sys', size: 9.0 * GB, hint: 'Windows virtual memory file. Leave it (Big hidden files explains it).', estimated: false },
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
    async icons(kind, keys) {
      await wait(250);
      if (!Array.isArray(keys) || keys.length > 300) return { error: 'Ask for at most 300 icons at once.' };
      return { icons: Object.fromEntries(keys.map(k => [k, kind === 'app' ? fakeIcon(k) : fakeIcon(String(k).split('\\').pop(), true)])) };
    },
    async apps_list(refresh) {
      await wait(refresh ? 1500 : 250);
      const list = apps.filter(a => installed.has(a.name));
      return { measured_at: now() - 3600, total: list.reduce((a, x) => a + x.total, 0), apps: list };
    },
    async app_plan(name) { await wait(250); return plan(name); },
    async app_uninstall(name, typedName) {
      await wait(2500);
      const a = apps.find(x => x.name === name);
      if (a && a.hard_block) return { error: `Linis won't uninstall ${name}: ${a.hard_block}.` };
      if (a && a.dev_tool && String(typedName || '').trim() !== name) return { error: `Linis won't uninstall ${name} unless you type its exact name (${name}): it's a programming tool, and your code projects may stop working. Nothing was changed.` };
      if (a && a.dev_tool) return { started: true, gone: false, message: `The uninstaller was cancelled. ${name} is still installed; nothing was changed.` };
      if (a && a.protected) return { error: `Linis won't uninstall ${name}: ${a.protected}.` };
      if (name === 'CapCut') return { started: false, gone: false, message: 'Couldn\'t start the uninstaller ([WinError 2] The system cannot find the file specified). Nothing was changed. You can Force remove CapCut, or use Settings > Apps.' };
      uninstallTries++;
      if (name === 'Steam' && uninstallTries % 2 === 1) return { started: true, gone: false, message: 'The uninstaller closed, but Windows still lists Steam.' };
      installed.delete(name);
      return { started: true, gone: true, message: 'Windows no longer lists it.' };
    },
    async force_plan(name) { await wait(400); return forcePlan(name); },
    async force_remove(name, typedName, confirm) {
      await wait(1800);
      const p = forcePlan(name);
      if (p.error) return p;
      if (p.blocked) return { error: `Linis won't remove ${name}, not even by force: ${p.blocked}.` };
      if (p.typed_name_required && String(typedName || '').trim() !== name) return { error: `Type ${name} exactly to force remove it. Nothing was changed.` };
      if (p.running.length) return { error: `${name} is running (${p.running.join(', ')}). Close it first. Nothing was changed.` };
      if (p.needs_admin && forceCancelOnce) { forceCancelOnce = false; return { batch_id: null, moved: [], permanent: [], skipped: [], registry_removed: false, cancelled: true, message: 'You declined the admin prompt. Nothing was changed.', moved_bytes: 0, free_before: freeBytes, free_after: freeBytes }; }
      const big = new Set(p.too_big.map(t => t.path));
      const ok = p.items.filter(i => i.ok);
      const moved = ok.filter(i => !big.has(i.path)).map(i => ({ path: i.path, size: i.size }));
      const permanent = confirm === 'delete' ? p.too_big : [];
      const skipped = confirm === 'delete' ? [] : p.too_big.map(x => ({ path: x.path, reason: 'too big for the Recycle Bin (not confirmed)' }));
      const before = freeBytes;
      freeBytes += permanent.reduce((x, i) => x + i.size, 0);
      const id = nextBatch++;
      const mb = moved.reduce((x, i) => x + i.size, 0);
      if (moved.length) bin.push({ id, label: `${name} (force removed)`, started_at: now(), items: moved.length, bytes: mb });
      installed.delete(name);
      return { batch_id: moved.length ? id : null, moved, permanent, skipped, registry_removed: true, cancelled: false,
        message: `${name} was force removed. Undo brings it back from the Recycle Bin.`, moved_bytes: mb, free_before: before, free_after: freeBytes };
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
        if (s.confidence === 'low' && s.kind !== 'screenshot') { out.needs_override.push({ id, name: s.name, evidence: ['Linis\'s proof is weak (low confidence): similar name to a newer file', 'opened 9 days ago'] }); return; }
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
      t.forEach(s => {
        suggestions.splice(suggestions.indexOf(s), 1);
        const k = shots.findIndex(x => x.id === s.id);
        if (k >= 0) shots.splice(k, 1);
      });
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
    async chat_warm() { return { ok: true }; },
    async chat_start(text) {
      const job = mockChat = { running: true, partial: '', reply: null };
      this.chat(text).then(async (r) => {
        const words = String(r.text || '').split(/(?<= )/);
        for (const w of words.slice(0, 80)) { job.partial += w; await wait(40); }
        job.reply = r; job.running = false;
      });
      return { started: true };
    },
    async chat_progress() { return { ...mockChat }; },
    async chat(text) {
      await wait(1400);
      const t = text.toLowerCase();
      const base = { tables: [], pending_action: null, overrides: [], model: 'mock (no model)' };
      if (t.includes('apps')) {
        return { ...base, text: 'Your **biggest apps**:\n- Steam — `41.2 GB` (games)\n- Adobe Premiere Pro — 14.6 GB\n- CapCut — 6.3 GB\n\nWant me to remove one? I\'ll always ask first.',
          tables: [{ title: 'Apps by size', columns: ['App', 'Total', 'Last active'], rows: [['Steam', '41.2 GB', '100 days ago'], ['Adobe Premiere Pro 2024', '14.6 GB', '40 days ago'], ['CapCut', '6.3 GB', '3 days ago']] }] };
      }
      if (t.startsWith('force')) {
        const nm = t.includes('python') ? 'Python 3.14.3 (64-bit)' : t.includes('edge') ? null : 'CapCut';
        if (!nm) return { ...base, text: 'I can\'t remove Microsoft Edge, not even by force, because it\'s part of Windows. What I can do instead: open Settings > Apps.' };
        return { ...base, text: `Force remove **${nm}** skips its own uninstaller. I'll show you exactly what goes to the Recycle Bin first.`, pending_action: { kind: 'force_remove', app: nm, target: null, summary: `Force removing ${nm}…`, needs_typed_name: nm.startsWith('Python') } };
      }
      if (t.includes('python')) return { ...base, text: '**Python 3.14.3 (64-bit)** is a programming tool. Your code projects may use it. I\'ll ask you to type its exact name first.', pending_action: { kind: 'remove_app', app: 'Python 3.14.3 (64-bit)', target: null, summary: 'Removing Python 3.14.3 (64-bit)…', needs_typed_name: true } };
      // "delete / remove / uninstall <app>" and "clear <app> cache": any app in the fake list (like actions.route).
      const appHit = apps.find(a => installed.has(a.name) && (t.includes(a.name.toLowerCase())
        || a.name.toLowerCase().split(/[^a-z0-9]+/).some(w => w.length >= 4 && new RegExp('\\b' + w + '\\b').test(t))));
      const wantsRemove = /\b(delete|remove|uninstall|get rid of|burahin|tanggalin)\b/.test(t);
      const wantsCache = /\b(clear|clean)\b/.test(t) && t.includes('cache');
      if (appHit && (wantsRemove || wantsCache)) {
        const a = appHit;
        if (a.protected && a.protected.includes('no uninstaller')) {
          return { ...base, text: `I can't uninstall **${a.name}** the normal way because it has no official uninstaller registered. What I can do instead: say "force remove ${a.name}" and I'll show you what moves to the Recycle Bin first.` };
        }
        if (a.protected) {
          return { ...base, text: `I can't remove **${a.name}**: ${a.protected}. What I can do instead: open Settings > Apps, where Windows manages it.` };
        }
        if (wantsCache) return { ...base, text: `**${a.name}** keeps cache and data Linis can clear without uninstalling it.`, pending_action: { kind: 'clear_cache', app: a.name, target: null, summary: `Clearing ${a.name}'s cache…` } };
        return { ...base, text: `**${a.name}** can be removed with its own uninstaller.${a.hint ? ' Note: ' + a.hint + '.' : ''}`, pending_action: { kind: 'remove_app', app: a.name, target: null, summary: `Removing ${a.name}…` } };
      }
      if (t.includes('temp')) {
        const days = /3 days?/.test(t) ? 3 : /30 days?/.test(t) ? 30 : /not in use/.test(t) ? 0 : 7;
        const destination = /recycle/.test(t) ? 'recycle' : 'permanent';
        return { ...base, text: `I'll scan your Temp folder for files ${days ? 'older than ' + days + ' days' : 'not in use'} and show you the list first. Nothing is deleted until you press the red button.`,
          pending_action: { kind: 'temp_clean', app: null, target: null, summary: `Old temp files: ${days ? 'older than ' + days + ' days' : 'everything not in use'}, ${destination === 'recycle' ? 'to the Recycle Bin' : 'deleted permanently'}`, options: { days, destination } } };
      }
      if (t.includes('hibernat') || t.includes('compact') || t.includes('wsl') || t.includes('shrink')) {
        const o = t.includes('hibernat') ? { key: 'hibernation', action: 'hibernate_off', options: {} } : t.includes('docker') ? { key: 'vhdx:docker-data', action: 'compact_vhdx', options: {} } : { key: 'vhdx:ubuntu', action: 'compact_vhdx', options: { trim: true } };
        return { ...base, text: 'I can do that with Windows\' own command. I\'ll show you the exact command and what you give up first. Windows will ask for admin permission.',
          pending_action: { kind: 'system_action', app: null, target: null, summary: o.key === 'hibernation' ? 'Turn off hibernation' : 'Compact ' + o.key.slice(5) + ' disk', options: o } };
      }
      if (t.includes('ollama') || t.includes('docker') || t.includes('cache')) {
        const docker = t.includes('docker');
        const o = docker ? { tools: ['docker'], docker_all: t.includes('prune') || t.includes('all') } : t.includes('ollama') ? { tools: ['ollama'], models: ['llama3.1:8b'] } : { tools: ['npm'] };
        return { ...base, text: `I can clear that with the tool's own command. I'll show you the exact command first.`,
          pending_action: { kind: 'cache_clear', app: null, target: null, summary: `Clear ${o.tools[0]}${o.models ? ' (' + o.models.join(', ') + ')' : ''}`, options: o } };
      }
      if (/^undo\b/.test(t)) return { ...base, text: 'I can put back the files from your last clean. They come out of the Recycle Bin to where they were.', pending_action: { kind: 'undo', app: null, target: null, summary: 'Undo the last clean' } };
      if (/^scan\b/.test(t)) return { ...base, text: 'A scan reads your folders again to find what can go. It only reads.', pending_action: { kind: 'scan', app: null, target: null, summary: 'Scan your folders' } };
      if (t.includes('clean')) return { ...base, text: 'I found **6.3 GB** Linis can prove is safe:\n- an old Windows ISO (6.2 GB)\n- a duplicate Zoom installer\n\nI can tick the proven ones for you.', pending_action: { kind: 'quick', app: null, target: null, summary: 'Tick 2 proven files (6.3 GB)' } };
      if (t.includes('video')) return { ...base, text: 'That file looks risky to tick.', overrides: [{ id: 5, name: 'video-render-old.mp4', evidence: ['Linis\'s proof is weak (low confidence)', 'personal file (video) — Linis never picks these on its own'] }] };
      return { ...base, text: 'Most of your space is in **Videos** (61 GB) and **Steam** games (40 GB).\nEscaping test: <img src=x onerror=alert(1)> stays as text.',
        tables: [{ title: 'Biggest folders', columns: ['Size', 'Folder'], rows: [['61.0 GB', H + '\\Videos'], ['40.2 GB', 'Steam games'], ['18.7 GB', H + '\\Downloads']] }] };
    },
  };

  window.pywebview = { api };
  window.dispatchEvent(new Event('pywebviewready'));
})();

'use strict';
/* 任务总览：真页面。数据全部来自 /api，排序、对不上、状态都用接口的结果，页面不自己判断。
 * 所有来自接口的文字都当纯文本放进页面（textContent），没有 innerHTML 拼接。 */

const POLL_MS = 10000;
let BY = 'user';      // 拍板人的名字，以服务给的为准
let TX = {}, LANG = '';      // 当前语言和它的词条，启动时向服务要（/api/texts）
function tx(key, vars = {}) {
  const entry = TX[key], s = entry && typeof entry === 'object' ? (vars.n === 1 ? entry.one : entry.other) : entry;
  return s == null ? key : s.replace(/\{(\w+)\}/g, (m, name) => (name in vars ? vars[name] : m));
}
const named = (prefix) => new Proxy({}, { get: (_, key) => TX[prefix + '.' + String(key)] });
const STATE_TEXT = named('state');
const CI_MARK = { passed: ['check', 'ok'], failed: ['x', 'bad'], pending: ['ciRun', ''], incomplete: ['ciSkip', ''] };
const DS_TEXT = named('ds');
/* activity（核心给的）→ 图标。running：绑着的会话确实在跑；open：进行中但说不清有没有人在跑 */
const DS_ICON = { running: 'doing', open: 'open', waiting: 'wait', stalled: 'stalled', planned: 'planned', paused: 'paused', done: 'done' };
const SES_ICON = { running: 'doing', waiting: 'wait', done: 'stalled', failed: 'bad', unreadable: 'open' };      // 会话行用同一套形状
const SES_TEXT = named('ses');
const PR_TEXT = named('pr');
/* CI 的值（适配层给的）：none 不显示；没跑成不标红；不认得的不显示，不露英文 */
const CI_TEXT = named('ci');
const INTERVALS = [1, 5, 15, 60];      // 分钟；接口里的 interval 是秒

/* ---------- 小工具 ---------- */
const $ = (s) => document.querySelector(s);
/* append 遇到 null、false、undefined 时跳过，免得它们变成页面上的字 */
for (const k of ['append', 'prepend']) { const orig = Element.prototype[k]; Element.prototype[k] = function (...a) { return orig.apply(this, a.flat(Infinity).filter((x) => x != null && x !== false)); }; }
const pad = (n) => String(n).padStart(2, '0');
const enc = encodeURIComponent;
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? '' : String(v));
  }
  for (const c of kids.flat(Infinity)) { if (c == null || c === false) continue; e.append(typeof c === 'object' && c.nodeType ? c : document.createTextNode(String(c))); }
  return e;
}
const SVG = {
  back: '<path d="m15 18-6-6 6-6"/>', x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>', warn: '<path d="M12 7v6"/><path d="M12 17h.01"/>',
  chat: '<path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H5l1.8-2.6A7.5 7.5 0 1 1 20 11.5z"/>',
  ask: '<path d="M9.5 9a2.5 2.5 0 1 1 3.6 2.2c-.8.5-1.1 1-1.1 1.8"/><path d="M12 17h.01"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 7.6h.01"/>',
  hourglass: '<path d="M7 4h10"/><path d="M7 20h10"/><path d="M8 4c0 4 4 5 4 8s-4 4-4 8"/><path d="M16 4c0 4-4 5-4 8s4 4 4 8"/>',
  gear: '<path d="M4 7h9"/><path d="M17 7h3"/><circle cx="15" cy="7" r="2"/><path d="M4 17h3"/><path d="M11 17h9"/><circle cx="9" cy="17" r="2"/>',
  /* PR：状态四个、检查四个，形状各不相同 */
  prOpen: '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M6 8.5v7"/><path d="M18 15.5V10a3 3 0 0 0-3-3h-3"/><path d="m14 4.5-2.5 2.5L14 9.5"/>',
  prDraft: '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M6 8.5v7"/><path d="M18 6h.01"/><path d="M18 11h.01"/>',
  prConflict: '<path d="M12 3.5 22 20H2z"/><path d="M12 10v4"/><path d="M12 17h.01"/>',
  prApproved: '<circle cx="9" cy="8" r="3.5"/><path d="M3 20c0-3.5 2.7-6 6-6s6 2.5 6 6"/><path d="m15.5 11 2 2 4-4"/>',
  ciRun: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>', ciSkip: '<path d="M6 12h12"/>'
};
function icon(n) { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); s.setAttribute('class', 'i'); s.setAttribute('viewBox', '0 0 24 24'); s.innerHTML = SVG[n]; return s; }
/* 链接只认 http 和 https；别的一律当纯文字 */
function safeUrl(u) { try { const x = new URL(String(u)); return x.protocol === 'http:' || x.protocol === 'https:' ? x.href : null; } catch { return null; } }
/* 打开负责人聊天的按钮。只有这里认配置放行的协议：PR 和正文里的链接是 agent 写的，仍只认 http、https。
 * 没有链接什么都不给。自定义协议不开新标签页，页面原地不动，交给系统去打开。 */
const NEVER_LINK = ['javascript:', 'file:', 'data:', 'vbscript:'];
function chatLink(space, focus) {
  const raw = ((S.space[space] || {}).owner_link) || '';
  let u; try { u = new URL(raw); } catch { return null; }
  const web = u.protocol === 'http:' || u.protocol === 'https:';
  if (!web && (NEVER_LINK.includes(u.protocol) || !((S.spaces || {}).link_schemes || []).includes(u.protocol.slice(0, -1)))) return null;
  return h('a', { class: 'chat', href: raw, target: web ? '_blank' : null, rel: 'noopener noreferrer', 'data-focus': focus }, icon('chat'), tx('ui.openChat'));
}
function linkOr(text, url, cls) {
  const href = safeUrl(url);
  return href ? h('a', { class: cls, href, target: '_blank', rel: 'noopener noreferrer' }, text, ' ↗') : h('span', { class: cls }, text);
}
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* 存不了只影响“有更新”标记 */ } }
};
const KIND_LABEL = named('kind');
/* 状态图标：读屏和悬停都有文字。hush：这一行自己有浮层，不再叠系统提示 */
function stIcon(kind, label, hush) {
  const lab = label === undefined ? KIND_LABEL[kind] : label;
  return h('span', { class: 'st ' + kind, role: lab ? 'img' : null, 'aria-label': lab || null, 'aria-hidden': lab ? null : 'true', title: (!hush && lab) || null },
    kind === 'done' ? icon('check') : kind === 'need' ? icon('ask') : kind === 'bad' ? icon('warn') : kind === 'wait' ? icon('hourglass') : null);
}
/* 要不要摆到他眼前由核心定；安静的只做成小标志。旧服务没有这个字段：照旧全摆出来 */
const isLoud = (m) => m.loud !== false;
const hasLoud = (f) => (f.mismatches || []).some(isLoud);
const sr = (t) => h('span', { class: 'sr' }, t);
/* 用 · 隔开的一行 */
/* 一行里并排的几项：靠间距分开，不放“·”，换行时不会留下孤零零的点 */
const dots = (list) => { const k = list.filter(Boolean); return k.length ? h('span', { class: 'dl' }, k.map((x) => (typeof x === 'object' && x.nodeType ? x : h('span', null, x)))) : null; };

/* ---------- 状态 ---------- */
const S = { spaces: null, space: {}, task: {}, missing: {}, at: 0, fail: null, skew: 0 };
const mem = {
  compose: new Map(),      // 首页卡上的留言框开着没有
  noteOpen: new Set(), reopen: new Set(), edit: new Set(), moreChanges: new Set(), moreDone: new Set(),
  closedOpen: new Set(), queueOpen: new Set(), waitOpen: new Set(), echoOpen: new Set(), peek: new Set(),
  view: store.get('tb.view', 'list'), sel: null, hov: null, selCol: null, loneOpen: new Set(),      // 依赖视图
  drafts: store.get('tb.drafts', {}), busy: {}, err: {}, copied: {}, recent: {}, touched: {},
  knownHome: {}, freshHome: new Set(),    // 首页上新出现“要你定”的空间
  order: {}, rk: '', down: false, composing: null, dirty: false, lastTouch: 0, force: false, scrollErr: null, settingsOpen: false
};
const nowSec = () => Date.now() / 1000 + S.skew;
function fmtTime(sec) {
  if (!sec) return '';
  const d = new Date(sec * 1000), n = new Date(nowSec() * 1000), hm = pad(d.getHours()) + ':' + pad(d.getMinutes());
  return d.toDateString() === n.toDateString() ? hm : (d.getMonth() + 1) + '-' + d.getDate() + ' ' + hm;
}
const minsAgo = (sec) => Math.max(0, Math.round((nowSec() - sec) / 60));

/* “有更新”：接口给每张卡的 seq，页面记上次看到的位置 */
const seenMap = store.get('tb.seen', {});
let baseCursor = store.get('tb.cursor', null);
function isNew(key, seq) { return seq != null && baseCursor != null && seq > Math.max(baseCursor, seenMap[key] || 0); }
function markSeen(key, seq) { if (seq != null && (seenMap[key] || 0) < seq) { seenMap[key] = seq; store.set('tb.seen', seenMap); } }
function saveCursor() { if (S.spaces) store.set('tb.cursor', S.spaces.cursor); }
const tkey = (space, key) => 't:' + space + '/' + key;

/* ---------- 路由 ---------- */
function route() {
  const seg = location.hash.replace(/^#/, '').split('/').filter(Boolean).map(decodeURIComponent);
  const r = { space: null, task: null };
  if (seg[0] === 's' && seg[1]) { r.space = seg[1]; if (seg[2] === 't' && seg[3]) r.task = seg[3]; }
  r.archived = seg[seg.length - 1] === 'archived' && (seg.length === 1 || (seg[0] === 's' && seg.length === 3));      // 归档抽屉开在哪一页上
  return r;
}
const hrefOf = (r) => '#/' + (r.space ? 's/' + enc(r.space) + (r.task ? '/t/' + enc(r.task) : '') : '') + (r.archived ? (r.space ? '/' : '') + 'archived' : '');
const depth = () => (history.state && history.state.d) || 0;
function go(r) { history.pushState({ d: depth() + 1 }, '', hrefOf(r)); onRoute(); }
function up() {
  const r = route();
  if (depth() > 0) { history.back(); return; }
  history.replaceState({ d: 0 }, '', hrefOf(r.task || r.archived ? { ...r, task: null, archived: false } : { space: null, task: null }));
  onRoute();
}
function onRoute() { tipHide(); menuHide(); render(); refresh(); }

/* ---------- 接口 ---------- */
class ApiError extends Error { constructor(msg, status) { super(msg); this.status = status; } }
async function api(path, body) {
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 8000);
  let res;
  try {
    res = await fetch(path, body
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ by: BY, ...body }), signal: ctl.signal, cache: 'no-store' }
      : { signal: ctl.signal, cache: 'no-store' });
  } catch { throw new ApiError(tx('ui.offline'), 0); } finally { clearTimeout(timer); }
  let json = null; try { json = await res.json(); } catch { /* 不是 JSON */ }
  if (!res.ok) throw new ApiError((json && json.error) || tx('ui.http', { status: res.status }), res.status);
  return json;
}
const spacePath = (n) => '/api/space?name=' + enc(n);
const taskPath = (s, k) => '/api/task?space=' + enc(s) + '&task=' + enc(k);
const missingOk = (e) => { if (e.status === 404) return { _missing: true }; throw e; };

/* 首页：以前没有待定、现在有了的空间，算新出现的“要你定” */
function trackHome(list) {
  for (const sp of list) {
    const prev = mem.knownHome[sp.name], n = sp.pending_count || 0;
    if (prev === 0 && n > 0) mem.freshHome.add(sp.name);
    if (n === 0) mem.freshHome.delete(sp.name);
    mem.knownHome[sp.name] = n;
  }
}

let refreshing = false, again = false;
async function refresh() {
  if (refreshing) { again = true; return; }
  refreshing = true;
  try {
    const r = route();
    const [sp, spc, tk] = await Promise.all([
      api('/api/spaces'),
      r.space ? api(spacePath(r.space)).catch(missingOk) : null,
      r.task ? api(taskPath(r.space, r.task)).catch(missingOk) : null
    ]);
    S.skew = sp.now - Date.now() / 1000;
    S.spaces = sp; S.at = sp.now; S.fail = null;
    BY = sp.user || BY;
    if (sp.lang && sp.lang !== LANG) return location.reload();      // 服务换了语言重启过：词条和它发来的话要对得上
    if (baseCursor == null) { baseCursor = sp.cursor; store.set('tb.cursor', baseCursor); }
    trackHome(sp.spaces);
    if (spc) {
      if (spc._missing) { S.missing['s:' + r.space] = true; }
      else { delete S.missing['s:' + r.space]; noteGone(S.space[r.space], spc); S.space[r.space] = grouped(spc); }
    }
    if (tk) {
      const k = r.space + '\u0001' + r.task;
      if (tk._missing) S.missing['t:' + k] = true; else { delete S.missing['t:' + k]; S.task[k] = tk; }
    }
    for (const [k, at] of Object.entries(mem.touched)) {
      const [sn, key] = k.split('\u0001'), card = S.space[sn] && S.space[sn].tasks.find((t) => t.key === key);
      if (card) markSeen(tkey(sn, key), card.seq);
      if (Date.now() - at > 15000) delete mem.touched[k];
    }
  } catch (e) {
    S.fail = { msg: e.status === 0 ? '' : e.message, status: e.status };
  } finally { refreshing = false; }
  render();
  if (again) { again = false; refresh(); }
}
/* 服务还没重启到带分组的版本时，接口里没有 groups：先全放进一张卡，页面照常能用 */
function grouped(sp) {
  if (sp.groups) return sp;
  const queued = (t) => (t.state === 'planned' || t.state === 'paused') && !t.decisions.length && !t.mismatches.length;
  const closed = (t) => t.state === 'done' && !t.decisions.length;
  const keys = (f) => sp.tasks.filter(f).map((t) => t.key);
  return { ...sp, queued: keys(queued), groups: [{ name: '', done: sp.tasks.filter((t) => t.state === 'done').length, total: sp.tasks.length,
    tasks: keys((t) => !queued(t) && !closed(t)), closed: keys(closed) }] };
}
/* 行里原来有的待定事项不见了：多半是被处理掉了，取一次详情，在行里留一条“已处理”的结果 */
function noteGone(prev, next) {
  if (!prev) return;
  const now = new Map(next.tasks.map((t) => [t.key, t]));
  for (const t of prev.tasks) {
    const n = now.get(t.key); if (!n) continue;
    const gone = t.decisions.filter((d) => !n.decisions.some((x) => x.id === d.id) && d.status !== 'open').map((d) => d.id);
    if (gone.length) api(taskPath(prev.name, t.key)).then((r) => {
      const k = prev.name + '\u0001' + t.key;       // 一件件处理完的要攒着，不能后一件顶掉前一件
      mem.recent[k] = (mem.recent[k] || []).filter((d) => !gone.includes(d.id)).concat(r.decisions.filter((d) => gone.includes(d.id) && d.status === 'processed'));
      render();
    }).catch(() => {});
  }
}

/* ---------- 写入：失败要明说，字留着，可以重试 ---------- */
async function submit(key, fn, ok, meta) {
  mem.busy[key] = true; delete mem.err[key]; render();
  try { const r = await fn(); delete mem.busy[key]; if (ok) ok(r); }
  catch (e) { delete mem.busy[key]; mem.err[key] = { msg: e.message || tx('ui.notSaved'), retry: () => submit(key, fn, ok, meta), ...(meta || {}) }; mem.scrollErr = key; if (key === 'settings') mem.forceSet = true; }
  render(); refresh();
}
function patchItem(item) {
  const fix = (list) => { const i = list ? list.findIndex((x) => x.id === item.id) : -1; if (i >= 0) { list[i] = item; return true; } return false; };
  for (const sp of Object.values(S.space)) { for (const t of sp.tasks) { fix(t.decisions) || fix(t.messages); } fix(sp.decisions); fix(sp.loose_messages); }
  for (const t of Object.values(S.task)) { fix(t.decisions) || fix(t.messages); }
}
const focusEl = (k) => { const i = document.querySelector('[data-focus="' + CSS.escape(k) + '"]'); if (i) i.focus(); };
function addMessage(item, space, task) {
  const home = !task && S.spaces && S.spaces.spaces.find((x) => x.name === space);
  if (home) (home.messages = home.messages || []).push(item);
  const sp = S.space[space]; if (sp) { if (task) { const t = sp.tasks.find((x) => x.key === task); if (t) t.messages.push(item); } else sp.loose_messages.push(item); }
  const d = S.task[space + '\u0001' + task]; if (d) d.messages.push(item);
}
function touch(space, task) { if (task) mem.touched[space + '\u0001' + task] = Date.now(); }
/* 答复没存上时要说清楚是哪一下没存上，让他重新点；选项和附言都留着 */
function answerMeta(body) {
  const choice = (body.choice || '').trim();
  if (choice) return { what: tx('ui.quoted', { text: choice }), again: tx('ui.clickAgain'), choice, noRetry: true };
  if (body.via === 'chat' && !(body.note || '').trim()) return { what: tx('ui.quoted', { text: tx('ui.answeredInChat') }), again: tx('ui.clickAgain'), noRetry: true };
  return { what: tx('ui.thatNote'), again: tx('ui.saveAgain'), noRetry: true };
}
function answer(d, body) {
  return submit('a:' + d.id, () => api('/api/answer', { id: d.id, ...body }), (item) => {
    patchItem(item); touch(item.space, item.task);
    for (const s of [mem.noteOpen, mem.reopen, mem.edit]) s.delete(d.id);
    delete mem.drafts['note:' + d.id]; delete mem.drafts['edit:' + d.id]; saveDrafts();
  }, answerMeta(body));
}
function sendMessage(space, task, draftKey) {
  const text = (mem.drafts[draftKey] || '').trim(); if (!text) return;
  return submit('m:' + draftKey, () => api('/api/message', { space, text, ...(task ? { task } : {}) }), (item) => {
    addMessage(item, space, task); touch(space, task);
    if ((mem.drafts[draftKey] || '').trim() === text) { delete mem.drafts[draftKey]; if (!task) mem.compose.delete(space); }      // 发的时候又写了别的：留着
    /* 首页卡上的框发完就收起，焦点别掉到页面开头 */
    if (!task && !route().space) setTimeout(() => { if (document.activeElement === document.body) focusEl('menu:space:' + space); }, 0);
    saveDrafts();
  });
}
async function copyText(t) {
  try { await navigator.clipboard.writeText(t); return true; } catch { /* 退回旧办法 */ }
  const ta = h('textarea', { style: 'position:fixed;opacity:0;left:-999px' }); ta.value = t; document.body.append(ta); ta.select();
  let ok = false; try { ok = document.execCommand('copy'); } catch { /* 复制不了 */ } ta.remove(); return ok;
}

/* ---------- 一条答复或留言的状态：已保存 / 没人看到 / 已看到 / 已处理 ---------- */
function stateNodes(it) {
  const out = [], when = it.status === 'processed' ? it.done_at : it.status === 'seen' ? it.seen_at : (it.answered_at || it.at);
  const line = h('div', { class: 'stline' });
  if (it.status === 'processed') line.append(h('span', { class: 'pill done' }, icon('check'), tx('ui.handled')), dots([fmtTime(when), it.done_by]));
  else if (it.status === 'seen') line.append(h('span', { class: 'pill seen' }, icon('check'), tx('ui.seen')), dots([fmtTime(when), it.seen_by]));
  else if (it.status === 'saved') line.append(h('span', { class: 'pill' }, tx('ui.saved')), fmtTime(when));
  else return out;
  out.push(line);
  if (it.status === 'saved' && it.unseen_overdue) {
    const cp = h('button', { class: 'btn small copy', type: 'button', onclick: async () => { if (await copyText(it.copy_text || '')) { mem.copied[it.id] = Date.now(); render(); } } },
      mem.copied[it.id] ? tx('ui.copied') : tx('ui.copyToWake'));
    out.push(h('div', { class: 'overdue' }, h('span', null, tx('ui.unseen')), it.copy_text && cp));
  }
  if (it.status === 'processed' && it.result) out.push(h('p', { class: 'res' }, h('b', null, tx('ui.result')), it.result));
  return out;
}
function errNode(key, noRetry) {
  const e = mem.err[key]; if (!e) return null;
  return h('div', { class: 'err', role: 'alert', 'data-err': key }, h('span', null, tx(e.what ? 'ui.failedWhat' : 'ui.failed', { what: e.what, msg: e.msg }) + (e.again ? tx('ui.and') + e.again : '')),
    !noRetry && !e.noRetry && h('button', { class: 'btn small ghost', type: 'button', onclick: e.retry }, tx('ui.retry')));
}

/* ---------- 待定事项 ---------- */
function decBlock(d, ctx) {
  const detail = ctx === 'detail', key = 'a:' + d.id, busy = !!mem.busy[key];
  const q = (lab) => h('p', { class: 'q' }, h('span', { class: 'lab' }, lab), d.question);
  const box = h('section', { class: 'dec ' + (detail ? '' : 'card-mode ') + (d.status === 'open' ? '' : d.status === 'processed' ? 'processed' : 'answered'), 'data-dec': d.id });
  const options = (cur, onPick) => h('div', { class: 'opts' + (d.options.length === 2 || d.options.length === 3 ? ' few' : '') }, d.options.map((o) =>
    h('button', { class: 'opt' + (cur === o ? ' cur' : '') + (mem.err[key] && mem.err[key].choice === o ? ' failed' : ''), type: 'button', disabled: busy, onclick: () => onPick(o) },
      h('span', { class: 't' }, o), d.suggestion && d.suggestion === o && h('span', { class: 'rec' }, tx('ui.suggested')))));
  const input = (draftKey, ph, onEnter) => {
    const i = h('input', { type: 'text', 'data-focus': draftKey, placeholder: ph, 'aria-label': ph, maxlength: '500', value: mem.drafts[draftKey] || '' });
    i.addEventListener('input', () => { mem.drafts[draftKey] = i.value; });
    if (onEnter) i.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); onEnter(); } });
    return i;
  };
  if (d.status === 'open' && !d.options.length) {      // 没给选项：写一句话就是答复
    const nk = 'note:' + d.id;
    const save = () => { const v = (mem.drafts[nk] || '').trim(); if (!v) { focusEl(nk); return; } if (!mem.busy[key]) answer(d, { note: v }); };
    box.append(q(tx('ui.yourCall')), d.background && h('p', { class: 'bg' }, d.background),
      h('div', { class: 'edit' }, input(nk, tx('ui.writeAnswer'), save), h('button', { class: 'btn small', type: 'button', disabled: busy, onclick: save }, tx('ui.save'))),
      h('div', { class: 'acts' }, h('button', { class: 'linkbtn', type: 'button', disabled: busy, onclick: () => answer(d, { via: 'chat' }) }, tx('ui.answeredInChat'))),
      errNode(key));
    return box;
  }
  if (d.status === 'open') {
    const nk = 'note:' + d.id, open = mem.noteOpen.has(d.id);
    box.append(q(tx('ui.yourCall')), d.background && h('p', { class: 'bg' }, d.background));
    if (open) box.append(h('div', { class: 'noteln' }, h('span', { class: 'nl' }, tx('ui.note')), input(nk, tx('ui.noteSaved'), null)));
    box.append(options(null, (o) => answer(d, { choice: o, note: (mem.drafts[nk] || '').trim() })));
    box.append(h('div', { class: 'acts' },
      h('button', { class: 'linkbtn', type: 'button', onclick: () => { mem.noteOpen.has(d.id) ? mem.noteOpen.delete(d.id) : mem.noteOpen.add(d.id); render(); if (mem.noteOpen.has(d.id)) focusEl(nk); } }, open ? tx('ui.collapse') : tx('ui.addNote')),
      h('button', { class: 'linkbtn', type: 'button', disabled: busy, onclick: () => answer(d, { via: 'chat' }) }, tx('ui.answeredInChat'))));
    box.append(errNode(key));
    return box;
  }
  const byChat = d.via === 'chat', done = d.status === 'processed';
  if (detail && done) {       // 翻篇的事：白底细框，答复一行，结果为主，状态缩在最底下
    box.className = 'dec quiet';
    const note = (d.note || '').trim(), choice = (d.choice || '').trim();
    const lead = choice ? [tx('ui.youChose'), h('b', null, choice)] : byChat ? [note ? tx('ui.youSaidInChat', { note }) : tx('ui.youAnsweredInChat')] : note ? [tx('ui.youAnswered', { note })] : null;
    box.append(h('p', { class: 'q' }, d.question));
    if (lead) box.append(h('p', { class: 'ans' }, lead, choice && note && (/[。！？；.!?;]$/.test(choice) ? '' : tx('ui.semi')) + note));
    if (d.result) box.append(h('p', { class: 'res' }, h('b', null, tx('ui.result')), d.result));
    box.append(h('div', { class: 'foot' }, icon('check'), [tx('ui.handled'), fmtTime(d.done_at), d.done_by].filter(Boolean).join(' · ')));
    return box;
  }
  box.append(q(done ? tx('ui.handled') : tx('ui.answered')));
  if (byChat) box.append(h('div', { class: 'chosen' }, tx('ui.youSayInChat')));
  else if (d.choice) box.append(h('div', { class: 'chosen' }, tx('ui.youChose'), h('b', null, d.choice)));
  if (d.note) box.append(h('p', { class: 'say' }, d.note));
  box.append(...stateNodes(d));
  if (!done) {
    const ek = 'edit:' + d.id, editing = mem.edit.has(d.id), re = mem.reopen.has(d.id);
    box.append(h('div', { class: 'acts' },
      d.options.length > 0 && h('button', { class: 'linkbtn', type: 'button', disabled: busy, onclick: () => { mem.reopen.has(d.id) ? mem.reopen.delete(d.id) : mem.reopen.add(d.id); render(); } }, re ? tx('ui.cancelChange') : tx('ui.change')),
      h('button', { class: 'linkbtn', type: 'button', disabled: busy, onclick: () => { mem.edit.has(d.id) ? mem.edit.delete(d.id) : mem.edit.add(d.id); render(); if (mem.edit.has(d.id)) focusEl(ek); } }, editing ? tx('ui.collapse') : (d.note ? tx('ui.addMore') : tx('ui.addNote')))));
    if (re) {
      if (d.status === 'seen') box.append(h('p', { class: 'hint' }, tx('ui.resendHint')));
      box.append(options(byChat ? null : d.choice, (o) => { if (o === d.choice) { mem.reopen.delete(d.id); render(); } else answer(d, { choice: o, note: '' }); }));
    }
    if (editing) {
      const save = () => { const v = (mem.drafts[ek] || '').trim(); if (!v) { focusEl(ek); return; } answer(d, byChat ? { choice: '', note: v, via: 'chat' } : { choice: d.choice || '', note: v }); };
      box.append(h('div', { class: 'edit' }, input(ek, d.note ? tx('ui.addMore') : tx('ui.addNote'), save), h('button', { class: 'btn small', type: 'button', disabled: busy, onclick: save }, tx('ui.save'))));
    }
    box.append(errNode(key));
  }
  return box;
}

/* ---------- 机器实况 ---------- */
function sessText(f) {
  if (f.state === 'unreadable') return f.error ? tx('ui.unreadableWhy', { why: f.error }) : tx('ses.unreadable');
  const waiting = f.waiting && f.state !== 'failed' && f.state !== 'done';
  if (waiting) return (f.state === 'running' ? tx('ui.waitingRunning') : tx('ses.waiting')) + (f.updated_at ? ' ' + tx('ui.minutes', { n: minsAgo(f.updated_at) }) : '');
  return SES_TEXT[f.state] || '';
}
const factLine = (f) => h('div', { class: 'fl' }, sessRow(f));      // 任务行里的会话：和别处同一种画法
const prNum = (u) => { const m = /\/(\d+)\/?(?:[?#].*)?$/.exec(String(u)); return m ? '#' + m[1] : String(u).replace(/^https?:\/\//, '').slice(0, 30); };
function prLine(p) {
  const bits = [PR_TEXT[p.state] || null];
  if (p.state !== 'unreadable' && p.state !== 'unread' && p.ci) { const ci = CI_TEXT[String(p.ci).toLowerCase()]; if (ci) bits.push('CI ' + ci); }
  return h('div', { class: 'fl' + (p.state === 'unreadable' ? ' dim' : '') }, dots([linkOr('PR ' + prNum(p.url), p.url), ...bits, p.state === 'unreadable' && p.error ? p.error : null]));
}
const mmText = (m) => m.text;       // 话本身要写清谁、什么事、要不要他做，不加“对不上”这类前缀

/* ---------- 标题旁的 PR：只看没合也没关的，挑最要紧的一个 ---------- */
const openPrs = (t) => (t.state === 'done' ? [] : (t.pr_facts || []).filter((p) => p.state !== 'merged' && p.state !== 'closed'));
const prUnknown = (p) => p.state === 'unreadable' || p.state === 'unread';
const prRank = (p) => (p.conflict ? 0 : p.ci === 'failed' ? 1 : p.review === 'changes_requested' ? 2 : prUnknown(p) ? 3 : p.ci === 'pending' ? 4 : p.review === 'approved' ? 5 : p.state === 'open' ? 6 : 7);
const prWords = (p) => (prUnknown(p) ? [tx('pr.unreadable')] : [PR_TEXT[p.state], p.conflict && tx('ui.conflict'),
  p.review === 'approved' && tx('ui.approved'), p.review === 'changes_requested' && tx('ui.changesRequested'), CI_TEXT[p.ci] && tx('ui.checks', { ci: CI_TEXT[p.ci] })]).filter(Boolean);
function prBadge(t, link) {
  const list = openPrs(t).sort((a, b) => prRank(a) - prRank(b)), p = list[0];
  if (!p) return null;
  const state = prUnknown(p) ? 'ask' : p.conflict ? 'prConflict' : p.state === 'draft' ? 'prDraft' : p.review === 'approved' ? 'prApproved' : 'prOpen';
  const mark = !prUnknown(p) && CI_MARK[p.ci];
  const label = 'PR ' + prNum(p.url) + tx('ui.colon') + prWords(p).join(tx('ui.comma')) + (list.length > 1 ? tx('ui.morePrs', { n: list.length - 1 }) : '');
  const cell = (name, cls) => h('i', { class: 'pi ' + cls, 'aria-hidden': 'true' }, icon(name));
  const kids = [cell(state, p.conflict ? 'bad' : p.review === 'approved' ? 'ok' : ''), prNum(p.url), mark && cell(mark[0], mark[1]), list.length > 1 && h('i', { class: 'more-n' }, '+' + (list.length - 1))];
  const href = link && safeUrl(p.url);
  return href ? h('a', { class: 'prb', href, target: '_blank', rel: 'noopener noreferrer', title: label, 'aria-label': label, 'data-focus': 'pr:' + t.key + ':' + p.url }, kids)
    : h('span', { class: 'prb', role: 'img', title: label, 'aria-label': label }, kids);
}
const prSig = (t) => openPrs(t).map((p) => [p.url, p.state, p.ci, p.review, p.conflict]);
const blocksNode = (t) => t.state !== 'done' && t.blocks > 0 && h('span', { class: 'blk' }, tx('ui.blocks', { n: t.blocks }));
function mmNode(list, soft) {
  if (!list || !list.length) return null;
  return h('div', { class: 'mm' + (soft ? ' soft' : '') }, list.map((m) => h('div', null, mmText(m))));
}
/* 详情里的会话和 PR：左边状态点加名字，右边淡色的读取时间。颜色只是辅助，状态照样写字 */
const readAt = (x) => x.read_at && h('span', { class: 'r' }, tx('ui.readAt', { time: fmtTime(x.read_at) }));
const sdot = (kind) => h('i', { class: 'sd ' + kind, 'aria-hidden': 'true' });
const focusKey = (el, k) => { if (el.tagName === 'A') el.setAttribute('data-focus', k); return el; };
function sessRow(f) {
  const name = focusKey(linkOr(f.name, f.link), 'ses:' + f.name);
  const kind = f.waiting && f.state !== 'failed' && f.state !== 'done' ? 'waiting' : f.state;
  const state = sessText(f);
  return h('div', { class: 'lr' }, stIcon(SES_ICON[kind] || 'open', ''),
    h('span', { class: 'l' }, name, state && ' · ' + state, f.doing && tx('ui.doing') + f.doing.map((t) => tx('ui.quoted', { text: t })).join(tx('ui.list')), f.reply && h('span', { class: 'reply' + (f.reply === tx('core.replyLost') ? ' warn' : '') }, f.reply)));
}
/* 一个会话一块：抽屉里和标题旁的小标志里都是它。mine：没主的会话，右上角带“…” */
function sessionBlock(f, mine) {
  return h('div', { class: 'fact' }, h('div', { class: 'top2' }, sessRow(f), mine && sessionMenu(f)),
    f.question && h('div', { class: 'qq' }, f.question), f.detail && h('div', null, f.detail), sessDigest(f));
}
function prRow(p) {
  const ci = p.state !== 'unreadable' && p.state !== 'unread' && p.ci && CI_TEXT[String(p.ci).toLowerCase()];
  const kind = p.state === 'unreadable' || p.state === 'unread' ? 'unreadable' : String(p.ci).toLowerCase() === 'failed' ? 'failed' : p.state === 'open' ? 'running' : p.state === 'merged' ? 'waiting' : 'done';
  return h('div', { class: 'lr' }, sdot(kind),
    h('span', { class: 'l' }, focusKey(linkOr('PR ' + prNum(p.url), p.url), 'pr:' + p.url),
      [PR_TEXT[p.state], p.conflict && tx('ui.conflict'), p.review === 'approved' && tx('ui.approved'), p.review === 'changes_requested' && tx('ui.changesRequested'), ci && 'CI ' + ci, p.state === 'unreadable' && p.error].filter(Boolean).map((x) => ' · ' + x)),
    readAt(p));
}
/* 摘要比会话读取时间早一小时以上，内容已经过时，不显示 */
function sessDigest(f) {
  const dg = f.digest;
  if (!dg || (!dg.summary && !dg.hint) || (dg.at && f.read_at && f.read_at - dg.at > 3600)) return null;
  return h('div', { class: 'dg' }, h('div', null, dg.at && h('span', { class: 'dgt' }, fmtTime(dg.at) + ' '), dg.summary), dg.hint && h('div', null, dg.hint));
}

/* ---------- 空间简介浮层 ---------- */
const pop = { el: null, btn: null, pinned: false, swallow: false };
function popHide() { if (!pop.el) return; pop.el.classList.remove('on'); if (pop.btn) pop.btn.setAttribute('aria-expanded', 'false'); pop.btn = null; pop.pinned = false; }
function popShow(btn, text, pinned) {
  if (!pop.el) { pop.el = h('div', { class: 'pop', role: 'tooltip', id: 'intro-pop' }); document.body.append(pop.el); }
  if (pop.btn && pop.btn !== btn) pop.btn.setAttribute('aria-expanded', 'false');
  pop.btn = btn; pop.pinned = pinned; pop.el.textContent = text;
  const w = Math.min(320, innerWidth - 24);
  pop.el.style.width = w + 'px'; pop.el.classList.add('on'); btn.setAttribute('aria-expanded', 'true');
  const r = btn.getBoundingClientRect(), ph = pop.el.offsetHeight;
  pop.el.style.left = Math.max(12, Math.min(r.left + r.width / 2 - 20, innerWidth - w - 12)) + 'px';
  pop.el.style.top = (r.bottom + 8 + ph > innerHeight - 8 ? Math.max(8, r.top - ph - 8) : r.bottom + 8) + 'px';
}
function introText(sp) { let t = sp.intro || ''; for (const p of [sp.name + '：', sp.name + ':']) if (t.startsWith(p)) t = t.slice(p.length).trim(); return t; }
function infoBtn(sp) {
  const text = introText(sp); if (!text) return null;
  return popWire(h('button', { class: 'info', type: 'button', 'aria-label': tx('ui.about', { name: sp.name }), 'aria-expanded': 'false', 'aria-controls': 'intro-pop' }, icon('info')), text);
}
function popWire(b, text) {
  b.addEventListener('click', (e) => { e.stopPropagation(); (pop.btn === b && pop.pinned) ? popHide() : popShow(b, text, true); });
  b.addEventListener('pointerenter', (e) => { if (e.pointerType === 'mouse' && !pop.pinned) popShow(b, text, false); });
  b.addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse' && pop.btn === b && !pop.pinned) popHide(); });
  return b;
}
const swallowNext = () => { pop.swallow = true; setTimeout(() => { pop.swallow = false; }, 500); };
document.addEventListener('pointerdown', (e) => {
  if (pop.btn && !pop.btn.contains(e.target) && !(pop.el && pop.el.contains(e.target))) { popHide(); swallowNext(); }
  const sp = $('#setp');
  if (mem.settingsOpen && !sp.contains(e.target) && !$('#gear').contains(e.target)) { setSettings(false); swallowNext(); }
}, true);
document.addEventListener('click', (e) => { if (pop.swallow) { pop.swallow = false; e.stopPropagation(); e.preventDefault(); } }, true);
window.addEventListener('scroll', (e) => { if (!(e.target && e.target.closest && e.target.closest('#setp'))) popHide(); }, true);
window.addEventListener('resize', popHide);

/* ---------- 行和空间标题的浮层：现状、下一步、链接、安静的情况 ----------
 * 浮层就放在行里面（fixed 定位，不被卡片裁掉），Tab 顺序和“移进去不消失”都不用另外处理。
 * data-tip-of 标出属于同一个浮层的元素：指针或焦点在其中任何一个上，它就留着。 */
const tip = { key: null, how: null, showT: 0, hideT: 0 };
const touchMode = () => matchMedia('(hover: none), (pointer: coarse), (max-width: 700px)').matches;
const tipBox = (key) => document.querySelector('.tip[data-tip-box="' + CSS.escape(key) + '"]');
const inTip = (node, key) => !!(node && node.closest && node.closest('[data-tip-of="' + CSS.escape(key) + '"]'));
function tipHide() {
  clearTimeout(tip.showT); clearTimeout(tip.hideT); tip.key = null; tip.how = null;
  for (const b of document.querySelectorAll('.tip.on')) b.classList.remove('on');
}
function tipShow(key, how) {
  const box = tipBox(key);
  if (!box || box.classList.contains('inline')) return;
  tipHide(); popHide(); tip.key = key; tip.how = how; box.classList.add('on'); tipPlace();
}
/* 默认放在下面，放不下放上面；任何时候都不盖住黄色的决策区，实在挤就缩小、自己滚动 */
function tipPlace() {
  if (!tip.key) return;
  const box = tipBox(tip.key), anchor = document.querySelector('[data-tip-anchor="' + CSS.escape(tip.key) + '"]');
  if (!box || !anchor) { tipHide(); return; }
  box.classList.add('on');
  const a = anchor.getBoundingClientRect(), head = Math.max(0, $('.top').getBoundingClientRect().bottom, $('#bars').getBoundingClientRect().bottom);
  if (a.bottom < head || a.top > innerHeight) { tipHide(); return; }
  const title = anchor.querySelector('.tm h3');
  let width = Math.min(460, innerWidth - 24), left = Math.max(12, Math.min((title || anchor).getBoundingClientRect().left - 13, innerWidth - width - 12));
  box.style.width = width + 'px'; box.style.maxHeight = 'none';
  const yellow = [...document.querySelectorAll('.dec, .ask')].map((e) => e.getBoundingClientRect());
  const span = () => {
    const hit = yellow.filter((r) => r.right > left && r.left < left + width);
    return { floor: Math.min(innerHeight - 8, ...hit.filter((r) => r.bottom > a.bottom - 3).map((r) => r.top - 3)),
      ceil: Math.max(head + 4, ...hit.filter((r) => r.top < a.top + 3).map((r) => r.bottom + 3)) };
  };
  const s = span(), below = s.floor - (a.bottom - 3), above = a.top + 3 - s.ceil, need = box.offsetHeight;
  let top, max = need;
  if (need <= below) top = a.bottom - 3;
  else if (need <= above) top = a.top + 3 - need;
  else if (Math.max(below, above) >= 90 || !title) { max = Math.max(48, below, above); top = below >= above ? a.bottom - 3 : a.top + 3 - max; }
  else {      // 上下都紧贴决策区：挪到这一行标题的右边
    left = Math.min(title.getBoundingClientRect().right + 8, innerWidth - 232); width = Math.min(460, innerWidth - left - 12);
    box.style.width = width + 'px';
    top = Math.max(a.top, span().ceil); max = Math.max(48, span().floor - top);
  }
  box.style.left = left + 'px'; box.style.top = top + 'px'; box.style.maxHeight = max + 'px';
}
function tipWire(el, key) {
  el.setAttribute('data-tip-of', key);
  el.addEventListener('pointerenter', (e) => {
    if (e.pointerType !== 'mouse') return;
    clearTimeout(tip.hideT); clearTimeout(tip.showT);
    if (tip.key !== key && tip.how !== 'pin') tip.showT = setTimeout(() => tipShow(key, 'hover'), 200);
  });
  el.addEventListener('pointerleave', (e) => {
    if (e.pointerType !== 'mouse') return;
    clearTimeout(tip.showT); clearTimeout(tip.hideT);
    if (tip.key === key && tip.how === 'hover') tip.hideT = setTimeout(tipHide, 250);
  });
  el.addEventListener('focusin', (e) => { if (!inTip(e.relatedTarget, key) && e.target.matches(':focus-visible')) tipShow(key, 'focus'); });
  /* 行重建时焦点会短暂离开，所以等一下再看它落在哪 */
  el.addEventListener('focusout', (e) => { if (!inTip(e.relatedTarget, key)) setTimeout(() => { if (tip.key === key && tip.how !== 'hover' && !inTip(document.activeElement, key)) tipHide(); }, 0); });
}
/* 浮层本体。手机上没有悬停：同一块内容展开在行里 */
function tipNode(key, label, kids) {
  const open = mem.peek.has(key);
  const box = h('div', { class: 'tip' + (open ? ' inline' : '') + (tip.key === key ? ' on' : ''), role: 'group', 'aria-label': label, tabindex: '-1', 'data-tip-box': key }, kids);
  tipWire(box, key);
  return box;
}
const peekToggle = (key) => { tipHide(); mem.peek.has(key) ? mem.peek.delete(key) : mem.peek.add(key); render(); };
/* 小标志：电脑上悬停看、点一下钉住；手机上点开在行内看 */
function flagBtn(key, label, focus) {
  return h('button', { class: 'flag', type: 'button', 'aria-label': label, 'aria-expanded': String(mem.peek.has(key)), 'data-focus': focus,
    onclick: (e) => { e.stopPropagation(); if (touchMode()) peekToggle(key); else if (tip.key === key && tip.how === 'pin') tipHide(); else tipShow(key, 'pin'); } }, icon('warn'));
}
document.addEventListener('pointerdown', (e) => { if (tip.key && !inTip(e.target, tip.key)) tipHide(); }, true);
window.addEventListener('scroll', (e) => { if (!(e.target && e.target.closest && e.target.closest('.tip'))) tipPlace(); }, true);
window.addEventListener('resize', tipPlace);

/* ---------- 设置：机器读会话的开关 ---------- */
function setSettings(on) {
  mem.settingsOpen = on; $('#gear').setAttribute('aria-expanded', String(on));
  if (!on) delete mem.err.settings;       // 关掉再开，不留上一次的报错
  $('#setp').classList.toggle('hidden', !on); if (on) renderSettings(true);
}
function saveDigest(body) {
  return submit('settings', () => api('/api/settings', body), (r) => { if (r && r.digest && S.spaces) Object.assign(S.spaces, { digest: r.digest, scan: r.scan }); });
}
function renderSettings(force) {
  const dg = S.spaces && S.spaces.digest, box = $('#setp');
  $('#gear').classList.toggle('hidden', !dg || !!route().space);
  if (!mem.settingsOpen || !dg) return;
  const sc = S.spaces.scan;      // 配置里没写扫描就是 null：没有这个开关
  if (!dg.available && !(sc && sc.available)) delete mem.err.settings;       // 没有密钥时旧报错不再说明任何事
  const sig = JSON.stringify([dg, sc, !!mem.busy.settings, mem.err.settings && mem.err.settings.msg]);
  if (!force && !mem.forceSet && box.dataset.sig === sig) return; mem.forceSet = false; box.dataset.sig = sig;
  const busy = !!mem.busy.settings, off = !dg.available || busy;
  const ae = document.activeElement, keep = ae && box.contains(ae) && ae.dataset.k;
  box.replaceChildren(...[
    h('label', { class: 'sw' }, h('input', { type: 'checkbox', 'data-k': 'on', checked: dg.enabled && dg.available, disabled: off, onchange: (e) => saveDigest({ digest_enabled: e.target.checked, digest_interval: dg.interval }) }), h('span', null, tx('ui.readSessions'))),
    !dg.available && h('p', { class: 'hint' }, tx(sc && sc.available ? 'ui.noDigest' : 'ui.noKey')),
    h('p', { class: 'hint' }, tx('ui.digestHint')),
    h('div', { class: 'seg' }, INTERVALS.map((m) => h('button', { type: 'button', 'data-k': 'i' + m, 'aria-pressed': String(dg.interval === m * 60), disabled: off, onclick: () => { if (dg.interval !== m * 60) saveDigest({ digest_enabled: !!dg.enabled, digest_interval: m * 60 }); } }, tx('ui.minutes', { n: m })))),
    h('p', { class: 'usage' }, tx('ui.usage', { n: dg.calls_today, input: dg.in_tokens_today, output: dg.out_tokens_today })),
    dg.error && h('p', { class: 'hint warnt' }, dg.error),
    sc && h('label', { class: 'sw next' }, h('input', { type: 'checkbox', 'data-k': 'scan', checked: sc.enabled, disabled: busy, onchange: (e) => saveDigest({ scan_enabled: e.target.checked }) }), h('span', null, tx('ui.scanLabel'))),
    sc && !sc.available && h('p', { class: 'hint' }, tx('ui.noKey')),
    sc && h('p', { class: 'hint' }, tx('ui.scanHint')),
    sc && h('p', { class: 'usage' }, tx('ui.usage', { n: sc.calls_today, input: sc.in_tokens_today, output: sc.out_tokens_today })),
    sc && sc.error && h('p', { class: 'hint warnt' }, sc.error),
    mem.err.settings && h('div', { class: 'err', role: 'alert' }, tx('ui.failed', { msg: mem.err.settings.msg }))].filter(Boolean));
  // 保存失败：开关和间隔以服务端当前的值为准，不停在刚点的状态
  if (keep) { const el = box.querySelector('[data-k="' + keep + '"]'); if (el && !el.disabled) el.focus({ preventScroll: true }); }
}

/* ---------- 卡片 ---------- */
function wire(card, open) {
  card.addEventListener('click', (e) => { if (e.target.closest('button,input,textarea,a,select,.cardmsg')) return; if (String(getSelection())) return; open(); });
  card.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target === card) open(); });
  if (!matchMedia('(pointer:coarse)').matches && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
    card.addEventListener('pointermove', (e) => { if (e.pointerType !== 'mouse' || card.querySelector('textarea:focus')) return; const r = card.getBoundingClientRect();
      card.style.setProperty('--ry', ((e.clientX - r.left) / r.width - .5) * 3 + 'deg'); card.style.setProperty('--rx', ((e.clientY - r.top) / r.height - .5) * -3 + 'deg'); });
    card.addEventListener('pointerleave', () => { card.style.removeProperty('--rx'); card.style.removeProperty('--ry'); });
  }
}
/* “在等”里的“你的答复”：答完还没处理时，只改显示，不改数据 */
function waitText(t) {
  /* 只在短进度里写了在等什么的，详情和展开行照样要看得到 */
  const w = t.waiting_on || (t.display_state === 'waiting' && t.stage) || '', ds = t.decisions || [];
  if (w && ds.some((d) => d.status === 'saved' || d.status === 'seen') && !ds.some((d) => d.status === 'open'))
    return w.replace(LANG === 'en' ? /你的答复(?!（)|\byour answer\b(?! \()/gi : /你的答复(?!（)/g, (m) => m + tx('ui.answeredNote'));
  return w;
}
/* 首页和空间页的卡片只有这一种：状态、标题、右上角“…”，副标题，提示条，脚。差别只来自数据 */
function cardNode({ cls, data, kind, label, title, tag, menu, sub, bar, lines, foot, open }) {
  const card = h('article', { class: 'card' + cls, tabindex: '0', ...data });
  card.append(h('div', { class: 'row' }, stIcon(kind, label), h('h2', { class: 'title' }, title), tag, menu), sub, bar, ...(lines || []), foot);
  if (open) wire(card, open); else card.classList.add('plain');
  return card;
}
/* ---------- 首页卡上给负责人留言 ---------- */
const spaceDraft = (name) => 'space:' + name;       // 和空间页底下那个框同一份草稿
/* 刷新后还有没发出去的字，就自己开着 */
function composing(name) {
  if (!mem.compose.has(name) && (mem.drafts[spaceDraft(name)] || '').trim()) mem.compose.set(name, true);
  return !!mem.compose.get(name);
}
/* 送不送得到，不顺利时才说 */
const reachNote = (reach) => !!reach && reach !== 'waiting' && h('p', { class: 'reach' }, tx('reach.' + reach));
function openCompose(name) { mem.compose.set(name, true); render(); focusEl('msg:' + spaceDraft(name)); }
/* 卡上摆最近一条没处理的；都处理了就摆最近处理完的那条 */
function cardMessages(sp) {
  const list = sp.messages || [], left = list.filter((m) => m.status !== 'processed'), last = left[left.length - 1] || list[list.length - 1];
  const open = composing(sp.name);
  if (!last && !open) return null;
  return h('div', { class: 'cardmsg' },
    last && [h('p', { class: 'say clamp2' }, h('b', null, tx('ui.yourMessage')), last.text), stateNodes(last), left.length > 1 && h('p', { class: 'note' }, tx('ui.moreMessages', { n: left.length - 1 }))],
    (open || (last && last.status === 'saved')) && reachNote(sp.reach),
    open && foldable(msgBox([], sp.name, null, spaceDraft(sp.name), tx('ui.messageSpace')), sp.name));
}
/* “收起”和“发送”同一行 */
function foldable(box, name) {
  box.querySelector('.msgbox').classList.add('open');     // 卡上的框是点开的：重画后按钮也在
  box.querySelector('.rowbtn').prepend(h('button', { class: 'fold', type: 'button', 'data-focus': 'fold:' + name,
    onclick: () => { mem.compose.set(name, false); render(); focusEl('menu:space:' + name); } }, tx('ui.collapse')));
  return box;
}
/* 现状那句，后面跟它最后一次写或确认的时间；被截成几行时时间停在右下角，不跟着截掉 */
function summaryLine(sp, cls) {
  return h('div', { class: 'sumline' }, h('p', { class: cls }, sp.summary), sp.summary_at && h('span', { class: 'at' }, tx('ui.summaryAt', { time: fmtTime(sp.summary_at) })));
}
function spaceCard(sp) {
  const nk = 's:' + sp.name, fresh = isNew(nk, sp.seq), p = sp.pending;
  const stats = dots([
    sp.task_count ? tx('ui.openTasks', { n: sp.task_count }) : null, sp.running ? tx('ui.runningTasks', { n: sp.running }) : null,
    sp.mismatches ? h('span', { class: 'bad' }, tx('ui.needLook', { n: sp.mismatches })) : null,
    sp.overdue ? h('span', { class: 'warn' }, tx('ui.notSeen', { n: sp.overdue })) : null,
    sp.unreadable ? unreadFlag(sp) : null]);
  return cardNode({ cls: p ? ' needbar' : '', data: { 'data-space': sp.name }, kind: p ? 'need' : DS_ICON[sp.activity] || 'planned',
    label: p ? tx('ui.yourCall') : sp.activity ? undefined : tx('ui.nothingActive'),
    title: [sp.name, infoBtn(sp)], tag: fresh && h('span', { class: 'tag' }, tx('ui.updated')),
    menu: menuBtn('space:' + sp.name, sp.name, () => [{ text: tx('ui.message'), run: () => openCompose(sp.name) }, archiveItem(sp.name, '', sp.name, sp.pending_count)]),
    lines: [cardMessages(sp)],
    sub: sp.summary && summaryLine(sp, 'sub clamp3'),
    bar: p && h('button', { class: 'ask', type: 'button', onclick: () => go({ space: sp.name, task: p.task || null }), 'aria-label': tx('ui.openQuestion') },
      h('b', null, tx('ui.yourCall')), h('span', { class: 'q' }, p.question), p.more > 0 && h('span', { class: 'more' }, tx('ui.moreQuestions', { n: p.more }))),
    foot: stats && h('div', { class: 'cardfoot' }, stats), open: () => go({ space: sp.name, task: null }) });
}
/* 没挂任务的会话：一个会话一张卡，问的话用和“要你定”同一条提示条 */
function sessionCard(f) {
  const mins = Math.max(1, Math.round((nowSec() - f.since) / 60)), lost = lostFact(f);
  const state = f.waiting ? tx('ui.waitingYou', { t: mins < 60 ? tx('ui.minutes', { n: mins }) : tx('ui.hours', { n: Math.floor(mins / 60) }) }) : sessText(f);
  return cardNode({ cls: f.waiting ? ' needbar' : '', data: { 'data-session': f.name },
    kind: lost || f.state === 'unreadable' || f.state === 'failed' ? 'bad' : f.waiting ? 'need' : f.state === 'running' ? 'doing' : 'stalled', label: state,
    title: linkOr(f.name, f.link), menu: sessionMenu(f), sub: h('p', { class: 'sub' }, tx('ui.unfiledShort') + ' · ' + state),
    bar: f.question && h('div', { class: 'ask' }, h('span', { class: 'q' }, f.question)),
    lines: [lost && h('p', { class: 'sub warnt' }, f.reply), sessDigest(f)] });
}
const cardSig = (f) => JSON.stringify([f.name, f.link, sessText(f), f.reply, f.question, f.state, f.waiting, f.deletable, f.digest, minute()]);

/* ---------- 右上角的“…”：管理操作只有这一个入口 ---------- */
let menu = null;        // { id, el }
function menuHide(refocus) {
  if (!menu) return;
  const b = document.querySelector('[data-focus="' + CSS.escape('menu:' + menu.id) + '"]');
  menu.el.remove(); menu = null;
  if (b) { b.setAttribute('aria-expanded', 'false'); if (refocus) b.focus(); }
}
function menuShow(btn, id, items, byKeyboard) {
  menuHide(); tipHide(); popHide();
  const el = h('div', { class: 'menu', role: 'menu' }, items.map((i, n) => [
    h('button', { type: 'button', role: 'menuitem', class: i.danger ? 'danger' : null, 'aria-disabled': i.disabled ? 'true' : null, 'aria-describedby': i.note ? 'why' + n : null,
      onclick: (e) => { e.stopPropagation(); if (i.disabled) return; noteAct(e); menuHide(byKeyboard); i.run(); } }, i.text),
    i.note && h('p', { id: 'why' + n }, i.note)]));
  document.body.append(el); menu = { id, el }; btn.setAttribute('aria-expanded', 'true');
  const r = btn.getBoundingClientRect(), w = el.offsetWidth, ht = el.offsetHeight;
  el.style.left = Math.max(8, Math.min(r.right - w, innerWidth - w - 8)) + 'px';
  el.style.top = (r.bottom + ht + 8 > innerHeight ? Math.max(8, r.top - ht - 4) : r.bottom + 4) + 'px';
  if (byKeyboard) el.querySelector('button').focus();
}
function menuBtn(id, name, items) {
  return h('button', { class: 'dots', type: 'button', 'aria-label': tx('ui.menuOf', { name }), 'aria-haspopup': 'menu', 'aria-expanded': String(!!menu && menu.id === id), 'data-focus': 'menu:' + id,
    onclick: (e) => { e.stopPropagation(); if (menu && menu.id === id) menuHide(); else menuShow(e.currentTarget, id, items(), e.detail === 0); } }, h('i'));
}
document.addEventListener('pointerdown', (e) => { if (menu && !menu.el.contains(e.target) && !e.target.closest('.dots')) { menuHide(); swallowNext(); } }, true);
window.addEventListener('scroll', (e) => { if (menu && !menu.el.contains(e.target)) menuHide(); }, true);
/* 动作做完按钮就没了，挪过来的别的东西不能接到双击的第二下。只挡同一处、紧接着的那一下 */
let acted = null;
const noteAct = (e) => { if (e.detail) acted = { t: e.timeStamp, x: e.clientX, y: e.clientY }; };
document.addEventListener('click', (e) => { if (acted && e.detail && e.timeStamp - acted.t < 350 && Math.hypot(e.clientX - acted.x, e.clientY - acted.y) < 12) { e.stopPropagation(); e.preventDefault(); } }, true);

/* ---------- 收拾看板：做完看服务返回的结果，真做成了才说做成了 ---------- */
let toastTimer;
function toast(text, undo) {
  const box = $('#toast'); clearTimeout(toastTimer);
  box.replaceChildren(h('div', { class: 'toast' }, h('span', null, text), undo && h('button', { type: 'button', onclick: (e) => { noteAct(e); box.replaceChildren(); undo(); } }, tx('ui.undo'))));
  toastTimer = setTimeout(() => box.replaceChildren(), 7000);
}
async function manage(path, body, done) {
  let r = null;
  try { r = await api(path, body); } catch (e) { toast(tx('ui.notDone', { why: e.message })); }
  if (r) done(r);
  refresh();
}
const notDone = (name) => toast(tx('ui.notDone', { why: name }));
const isArchived = (list, space, key) => (list || []).some((a) => a.space === space && a.key === key);
const archiveItem = (space, key, name, open) => ({ text: tx(key ? 'ui.archive' : 'ui.archiveSpace'), disabled: open > 0, note: open > 0 ? tx('ui.needFirst', { n: open }) : '', run: () => archive(space, key, name) });
function archive(space, key, name) {
  manage('/api/archive', { space, task: key }, (r) => (isArchived(r.archived, space, key) ? toast(tx('ui.didArchive', { name }), () => unarchive(space, key, name)) : notDone(name)));
}
function unarchive(space, key, name) {
  manage('/api/unarchive', { space, task: key }, (r) => (isArchived(r.archived, space, key) ? notDone(name) : toast(tx('ui.didRestore', { name }))));
}
const sessionMenu = (f) => menuBtn('session:' + f.name, f.name, () => [{ text: tx('ui.delete'), danger: true, disabled: !f.deletable,
  note: f.deletable ? '' : tx(f.state === 'running' ? 'ui.runningNote' : 'ui.ownerNote'), run: () => dismiss(f.name) }]);
function dismiss(name) {
  const undo = () => manage('/api/restore', { session: name }, (r) => (r.hidden ? notDone(name) : toast(tx('ui.didRestore', { name }))));
  manage('/api/dismiss', { session: name }, (r) => (r.hidden ? toast(tx('ui.didDelete', { name }), undo) : notDone(name)));
}
const pageMenu = () => menuBtn('page', tx('ui.page'), () => {
  const n = (S.spaces && S.spaces.archived || []).length;
  return [{ text: tx('ui.archivedCount', { n }), disabled: !n, run: () => go({ ...route(), task: null, archived: true }) }];
});
function renderArchive() {
  const d = $('#drawer'), list = S.spaces.archived || [], sig = 'archive|' + JSON.stringify(list);
  if (d.dataset.sig !== sig) {
    d.replaceChildren(h('div', null,
      h('div', { class: 'dh' }, h('button', { class: 'crumb', type: 'button', onclick: up }, icon('back'), tx('ui.back')),
        h('span', { class: 'where' }), h('button', { class: 'x', type: 'button', 'aria-label': tx('ui.close'), onclick: up }, icon('x'))),
      h('h2', null, tx('ui.archived')), !list.length && h('p', { class: 'empty' }, tx('ui.nothingArchived')),
      list.map((a) => h('div', { class: 'arch' }, h('div', null, h('b', null, a.title), h('span', null, a.kind === 'space' ? tx('ui.kindSpace') : tx('ui.kindTask', { space: a.space }))),
        menuBtn('arch:' + a.space + '/' + a.key, a.title, () => [{ text: tx('ui.restore'), run: () => unarchive(a.space, a.key, a.title) }])))));
    d.dataset.sig = sig; d.dataset.rk = 'archive';
  }
  d.classList.add('open'); d.setAttribute('aria-hidden', 'false'); $('#scrim').classList.add('on'); document.documentElement.classList.add('lock');
}
/* 首页卡片会跟着指针倾斜，浮层放不进卡里，用和简介一样的那个 */
function unreadFlag(sp) {
  const text = tx('ui.sessionsUnreadable', { n: sp.unreadable }), b = h('button', { class: 'flag', type: 'button', 'aria-label': text, 'aria-expanded': 'false', 'aria-controls': 'intro-pop' }, icon('warn'));
  return popWire(b, text);
}
const dsKind = (t) => DS_ICON[t.activity || t.display_state] || (t.state === 'done' ? 'done' : t.state === 'planned' ? 'planned' : t.state === 'paused' ? 'paused' : 'open');
/* 会话正常时什么都不说。答复没送到要摆出来，读不到和失败只进小标志 */
const lostFact = (f) => f.reply === tx('core.replyLost');
/* 标题旁的小蓝点：上次打开之后变过 */
const newDot = () => h('span', { class: 'dot', role: 'img', 'aria-label': tx('ui.updated'), title: tx('ui.updated') });
const toggle = (set, key) => () => { set.has(key) ? set.delete(key) : set.add(key); render(); };
const waitLabel = (t) => { const w = waitText(t); return w && (/^(等|wait(ing)?\b)/i.test(w) || !t.waiting_on ? w : tx('ui.waitingFor', { what: w })); };
/* ---------- 在等谁 ---------- */
const openWaits = (t) => (t.waits || []).filter((w) => !w.done);
/* 还没合入的等待链接。nodes 为真时给带链接的节点，否则给一句话；没有就是空 */
const openLinks = (t) => (t.pr_waits || []).filter((p) => !p.met);
const linkNote = (p) => (p.state === 'closed' ? tx('ui.closedUnmerged') : p.state === 'unreadable' || p.state === 'unread' ? tx('ui.unreadNote') : '');
function linkWaits(t, nodes) {
  const list = openLinks(t); if (!list.length) return nodes ? null : '';
  /* 句子里的链接不带外链箭头 */
  const link = (p) => (safeUrl(p.url) ? h('a', { class: 'who', href: safeUrl(p.url), target: '_blank', rel: 'noopener noreferrer', 'data-focus': 'pw:' + t.key + ':' + p.url }, prNum(p.url)) : prNum(p.url));
  const items = list.map((p, i) => [i > 0 ? tx('ui.list') : '', nodes ? link(p) : prNum(p.url), linkNote(p)]);
  return nodes ? h('span', null, tx('ui.mergeList'), items) : tx('ui.mergeList') + items.map((x) => x.join('')).join('');
}
/* 填了条件字段（前置任务或等 PR）时，waiting_on 是另外的事 */
const checked = (t) => (t.waits_for || []).length || (t.waits_for_prs || []).length;
/* 有结果的那句话；没有结果为 ''。还在转圈（接着做了）的、还有 PR 没合的不算 */
const waitResult = (t) => (t.display_state === 'running' || openLinks(t).length ? '' : (t.waits_for_prs || []).length ? (t.cleared ? tx('ui.cleared') : '') : t.ready ? tx('ui.ready') : (t.passed || []).join(tx('ui.list')));
const outside = (t) => (checked(t) && t.waiting_on ? waitText(t) : '');
/* 有结果之后还剩什么在等：别的任务、外部的事；文字里认的、认不全时照抄原话 */
const leftover = (t) => (openWaits(t).length || checked(t) ? outside(t) : waitLabel(t));
function whoText(t) {
  const names = openWaits(t).map((w) => w.title).join(tx('ui.list')), links = linkWaits(t);
  const named = names ? tx('ui.waitingFor', { what: [names, outside(t)].filter(Boolean).join(tx('ui.comma')) }) : '';
  const still = [named, links, !names && links ? outside(t) : ''].filter(Boolean).join(tx('ui.comma'));
  if (waitResult(t)) return [waitResult(t), still || leftover(t)].filter(Boolean).join(tx('ui.comma'));
  return still || waitLabel(t);
}
/* 任务名可点；没有前置任务、也没有结果时返回 null，照旧用短进度 */
function whoNode(t, spaceName) {
  const result = waitResult(t), list = openWaits(t), other = outside(t), links = linkWaits(t, true);
  if (!list.length && !links) return result ? h('span', null, [result, leftover(t)].filter(Boolean).join(tx('ui.comma'))) : null;
  return h('span', null, result && result + tx('ui.comma'), list.length > 0 && [tx('ui.waitingPrefix'), list.map((w, i) => [i > 0 && tx('ui.list'), h('button', { class: 'who', type: 'button', 'data-focus': 'who:' + t.key + ':' + w.key, onclick: () => go({ space: spaceName, task: w.key }) }, w.title)])],
    list.length > 0 && links && tx('ui.comma'), links, other && h('span', { class: 'ext' }, tx('ui.comma') + other));
}
const recentOf = (t, spaceName) => (mem.recent[spaceName + '\u0001' + t.key] || []).filter((d) => !(t.decisions || []).some((x) => x.id === d.id));
/* “已处理”回音：一两条直接摆出来，三条起收成一行 */
function echoNode(key, list) {
  const line = (d) => h('div', { class: 'donebar', title: d.question }, icon('check'), h('span', null, d.result ? tx('ui.handledResult', { result: d.result }) : tx('ui.handled')));
  if (list.length < 3) return list.map(line);
  const open = mem.echoOpen.has(key);
  return [h('button', { class: 'donebar sum', type: 'button', 'aria-expanded': String(open), 'data-focus': 'echo:' + key, onclick: toggle(mem.echoOpen, key) },
    icon('check'), h('span', null, tx('ui.handledCount', { n: list.length })), h('span', { class: 'chev', 'aria-hidden': 'true' })), open && list.map(line)];
}
/* 一件任务上不用他管的情况：卡自己的、会话级的、读不到和失败的会话 */
function quietNotes(t, shared) {
  const own = t.mismatches || [], out = own.concat(shared).filter((m) => !isLoud(m)).map((m) => h('span', null, m.text));
  if (t.state !== 'done') for (const f of t.facts || []) {
    if (lostFact(f) || !(f.state === 'unreadable' || (f.state === 'failed' && !own.some((m) => m.kind === 'ended')))) continue;
    out.push(h('span', null, safeUrl(f.link) ? linkOr(tx('session.name', { name: f.name }), f.link) : tx('session.name', { name: f.name }), ' ' + sessText(f)));
  }
  return out.map((n) => h('p', { class: 'note' }, n));
}
/* 这一行要不要摊开：要他定，或有得他出面的事。其余收成一行 */
function rowState(t, shared) {
  const card = (t.mismatches || []).filter(isLoud), lost = (t.facts || []).filter(lostFact), late = (t.messages || []).filter((m) => m.unseen_overdue);
  return { card, lost, late, full: !!((t.decisions || []).length || card.length || lost.length || late.length || shared.some(isLoud)) };
}
const sharedOf = (sp, key) => (sp.session_mismatches || []).filter((m) => (m.tasks || []).some((x) => x.key === key));
/* now：行里直接带现状（依赖视图下面那张紧凑列表），浮层里就不再重复 */
function taskRow(t, spaceName, shared, now) {
  const done = t.state === 'done', decs = t.decisions || [], st = rowState(t, shared), notes = quietNotes(t, shared);
  const key = tkey(spaceName, t.key), open = () => go({ space: spaceName, task: t.key });
  const w = !done && !decs.length && whoText(t), who = !done && whoNode(t, spaceName);
  /* 普通任务行右侧：在等哪件任务（可点）；否则短进度，没写又在等的写“等 X” */
  const stageText = !done && !st.full && (who || (t.stage || '').trim() || waitLabel(t));
  const kind = decs.some((d) => d.status === 'open') ? 'need' : st.card.length || st.lost.length ? 'bad' : dsKind(t);
  const status = !decs.length && t.status && h('span', null, sr(tx('ui.now')), t.status);
  const next = !decs.length && !done && t.next && h('span', { class: 'nx' }, h('i', { 'aria-hidden': 'true' }, '→ '), sr(tx('ui.next')), t.next);
  const prs = (t.prs || []).map((u) => { const a = linkOr('PR ' + prNum(u), u, 'chip'); a.setAttribute('data-focus', 'pr:' + t.key + ':' + u); return a; });
  /* 收起的行把这些放进浮层；摊开的行照旧摆着，浮层里只有小标志那几句 */
  const inside = st.full ? notes : [!now && status && h('p', null, status), next && h('p', null, next), w && h('p', { class: 'tipw' }, sr(tx('ui.waitsOn')), w),
    prs.length > 0 && h('div', { class: 'chips' }, prs), ...notes].filter(Boolean);      // 浮层里照旧列全部链接
  const row = h('div', { class: 'tr' + (done ? ' closed' : '') + (st.full ? '' : ' slim'), 'data-task': t.key });
  const flag = notes.length > 0 && flagBtn(key, tx('ui.sessionsOf', { title: t.title }), 'flag:' + t.key);
  const more = !st.full && inside.length > 0 && h('button', { class: 'peek', type: 'button', 'aria-label': tx('ui.expand', { title: t.title }), 'aria-expanded': String(mem.peek.has(key)),
    'data-focus': 'peek:' + t.key, onclick: () => peekToggle(key) }, h('span', { class: 'chev', 'aria-hidden': 'true' }));
  row.append(h('div', { class: 'th' }, kind === 'wait' && w && !st.full ? stIcon('wait', w, true) : stIcon(kind, undefined, !st.full),
    h('div', { class: 'tm' }, h('h3', null, h('button', { class: 'tt', type: 'button', 'data-focus': 'row:' + t.key, onclick: open }, t.title)),
      !done && isNew(key, t.seq) && newDot(),
      prBadge(t, true),
      blocksNode(t),
      flag,
      st.full && w && h('span', { class: 'tw' }, sr(tx('ui.waitsOn')), who || w),
      stageText && h('span', { class: 'ts' }, sr(tx('ui.stage')), stageText)),
    more,
    menuBtn('task:' + spaceName + '/' + t.key, t.title, () => [archiveItem(spaceName, t.key, t.title, decs.filter((d) => d.status === 'open').length)])));
  if (now && !st.full && t.status) row.append(h('p', { class: 't2 now clamp2' }, sr(tx('ui.now')), t.status));
  const box = inside.length > 0 && tipNode(key, tx(st.full ? 'ui.sessionsOf' : 'ui.statusOf', { title: t.title }), inside);
  if (box) {
    row.append(box);
    if (st.full) { if (flag) { tipWire(flag, key); flag.setAttribute('data-tip-anchor', key); } }
    else { tipWire(row, key); row.setAttribute('data-tip-anchor', key); }
  }
  /* 有待定事项时只放决策区，现状和下一步在详情里 */
  if (st.full && (status || next)) row.append(h('p', { class: 't2' }, status, next));
  row.append(echoNode(spaceName + '/' + t.key, recentOf(t, spaceName)), decs.map((d) => decBlock(d, 'card')),
    st.late.map((m) => h('div', { class: 'late' }, h('p', { class: 'say' }, m.text), stateNodes(m))),
    st.lost.map(factLine), mmNode(st.card));
  row.addEventListener('click', (e) => { if (e.target.closest('button,input,textarea,a,select,.tip,.opts,.acts,.noteln,.edit')) return; if (String(getSelection())) return; open(); });
  return row;
}
/* 只比行里看得见的东西：会话心跳每半分钟变一次读取时间，不能因此把正在打字的框换掉 */
function rowSig(t, spaceName, shared) {
  return JSON.stringify([t.title, t.state, t.display_state, t.activity, t.status, t.stage, t.next, waitText(t), t.waits_for, t.prs, prSig(t), t.waits, t.pr_waits, t.cleared, t.ready, t.passed, t.blocks, t.decisions, t.mismatches, shared.map((m) => [m.text, isLoud(m)]),
    t.facts.map((f) => (lostFact(f) || f.state === 'unreadable' || f.state === 'failed') && [f.name, f.link, sessText(f), f.reply, lostFact(f) && fmtTime(f.read_at)]),
    (t.messages || []).filter((m) => m.unseen_overdue).map((m) => [m.id, m.text, mem.copied[m.id] ? 1 : 0]), mem.peek.has(tkey(spaceName, t.key)),
    isNew(tkey(spaceName, t.key), t.seq), recentOf(t, spaceName), mem.echoOpen.has(spaceName + '/' + t.key), decSig(t.decisions)]);
}
/* 组标题：组名，右侧已收口几件；有收起的行才能点 */
function groupHead(space, g) {
  const key = space + '\u0001' + g.name, open = mem.closedOpen.has(key), count = g.done > 0 && tx('ui.doneCount', { done: g.done, total: g.total });
  return h('div', { class: 'gh' }, g.name && h('h2', null, g.name),
    count && (g.closed.length ? h('button', { class: 'gc', type: 'button', 'aria-expanded': String(open), 'aria-label': (g.name ? g.name + tx('ui.comma') : '') + count,
      'data-focus': 'gc:' + g.name, onclick: toggle(mem.closedOpen, key) }, count, h('span', { class: 'chev', 'aria-hidden': 'true' })) : h('span', { class: 'gc' }, count)));
}
/* 页面最底下：还没开工和暂停的，一行写清，点开看各自在等什么 */
function queueNode(space, list, sp) {
  const open = mem.queueOpen.has(space);
  const fresh = (t) => isNew(tkey(space, t.key), t.seq) && newDot();
  const flag = (t) => {       // 整行是一个按钮，里面只放图标；点进详情看原话
    const text = quietNotes(t, sharedOf(sp, t.key)).map((n) => n.textContent).join('\n');
    return text && h('span', { class: 'flag', role: 'img', 'aria-label': text, title: text }, icon('warn'));
  };
  const box = h('section', { class: 'queue', 'aria-label': tx('ui.queued') });
  box.append(h('button', { class: 'qsum', type: 'button', 'aria-expanded': String(open), 'data-focus': 'queue', onclick: toggle(mem.queueOpen, space) },
    h('b', null, tx('ui.queuedCount', { n: list.length })), list.map((t, i) => h('span', null, t.title, !open && fresh(t), !open && flag(t), i < list.length - 1 && tx('ui.semi'))),
    h('span', { class: 'chev', 'aria-hidden': 'true' })));
  if (open) box.append(...list.map((t) => h('div', { class: 'qline' }, h('button', { class: 'qrow', type: 'button', 'data-task': t.key, 'data-focus': 'q:' + t.key, onclick: () => go({ space, task: t.key }) },
    stIcon(dsKind(t)), h('span', { class: 'qt' }, t.title), prBadge(t), blocksNode(t), fresh(t), flag(t), h('span', { class: 'qw' }, whoText(t) || DS_TEXT[t.display_state] || '')),
    menuBtn('task:' + space + '/' + t.key, t.title, () => [archiveItem(space, t.key, t.title, 0)]))));
  return box;
}
/* ---------- 组底的“等待中”：样子同“排队中”；收不收由服务定（tucked） ---------- */
/* 刚处理完、行里还挂着结果的这一会儿不收 */
const tuckedIn = (sp, space, rows) => rows.filter((k) => sp.tucked && sp.tucked[k] && !recentOf(sp.tasks.find((t) => t.key === k), space).length);
/* “等上游 3 · 等 owner”：多的在前，认不出的放最后；只有一件时直接写它在等什么。PR 出了问题另说一句，免得收起来就看不见 */
function waitSummary(list, targets) {
  const n = {};
  for (const t of list) n[targets[t.key]] = (n[targets[t.key]] || 0) + 1;
  for (const k of Object.keys(n)) {       // 任务名长：只有两行以上等同一件才点名，其余合起来说，名字展开看
    if (k.startsWith(tx('ui.quoteOpen')) && n[k] < 2) { n[tx('ui.otherTask')] = (n[tx('ui.otherTask')] || 0) + n[k]; delete n[k]; }
  }
  const what = list.length === 1 ? [whoText(list[0])] : Object.keys(n).sort((a, b) => (a === tx('core.otherWait')) - (b === tx('core.otherWait')) || n[b] - n[a])
    .map((k) => tx('ui.waitGroup', { what: (/^[!-~]/.test(k) ? tx('ui.cjkGap') : '') + k }) + (n[k] > 1 ? ' ' + n[k] : ''));
  const bad = [[tx('ui.prConflict'), (p) => p.conflict], [tx('ui.checksFailed'), (p) => p.ci === 'failed']]
    .map(([label, test]) => [label, list.filter((t) => openPrs(t).some(test)).length]).filter((x) => x[1]);
  return what.concat(bad.map((x) => x.join(' '))).join(' · ');
}
const headless = (text) => { const lead = tx('ui.headPrefix'); return lead && text.startsWith(lead) ? text.slice(lead.length) : text; };
function waitsHead(space, group, list, targets) {
  const key = space + '\u0001' + group, open = mem.waitOpen.has(key);
  return h('div', { class: 'waits' }, h('button', { class: 'qsum', type: 'button', 'aria-expanded': String(open), 'data-focus': 'waits:' + group, onclick: toggle(mem.waitOpen, key) },
    h('b', null, tx('ui.waitingCount', { n: list.length })), h('span', null, headless(waitSummary(list, targets))),
    !open && list.some((t) => isNew(tkey(space, t.key), t.seq)) && newDot(),
    h('span', { class: 'chev', 'aria-hidden': 'true' })));
}
/* ---------- 依赖视图：分层由服务给（graph），这里只摆卡、画线、点亮一条链 ---------- */
const WIDE = window.matchMedia('(min-width:900px)');      // 窄屏上下排，不画线，靠卡上的“等 X”
const depsOn = (sp) => mem.view === 'deps' && !!(sp && sp.graph);
const graphNow = () => { const sp = S.space[route().space]; return sp && sp.graph; };
function viewSwitch(sp) {
  if (!sp.graph) return null;       // 服务还是旧版：只有列表
  const tab = (v, label) => h('button', { type: 'button', 'aria-pressed': String((mem.view === 'deps') === (v === 'deps')), 'data-focus': 'view:' + v,
    onclick: () => { mem.view = v; store.set('tb.view', v); render(); } }, label);
  return h('div', { class: 'views', role: 'group', 'aria-label': tx('ui.view') }, tab('list', tx('ui.viewList')), tab('deps', tx('ui.deps')));
}
function depNode(t, space, shared, G) {
  const st = rowState(t, shared), asking = (t.decisions || []).some((d) => d.status === 'open'), held = G.held[t.key];
  const kind = asking ? 'need' : st.card.length || st.lost.length ? 'bad' : dsKind(t);
  /* “等谁”照图里的线写，和画出来的一一对应；有结果的那句、外部的事跟在后面 */
  const before = G.edges.filter(([, c]) => c === t.key).map(([p]) => p), titles = new Map(S.space[space].tasks.map((x) => [x.key, x.title]));
  const name = (p) => h('button', { class: 'who', type: 'button', 'data-focus': 'who:' + t.key + ':' + p, onclick: () => go({ space, task: p }) }, titles.get(p));
  const more = [waitResult(t), linkWaits(t, true), outside(t)].filter(Boolean);      // 板外的事画不出线，不能跟着任务名一起被截掉
  const now = (t.status || '').trim();
  let side;       // 有现状就不再写短进度；在等的照旧写“等 X”
  if (!before.length) side = whoNode(t, space) || (t.display_state === 'waiting' && waitLabel(t)) || (!now && ((t.stage || '').trim() || waitLabel(t)));
  else if (!WIDE.matches) side = h('span', null, tx('ui.waitingPrefix'), before.map((p, i) => [i > 0 && tx('ui.list'), name(p)]), more.map((x) => h('span', { class: 'ext' }, tx('ui.comma') + x)));
  const short = before.length && WIDE.matches ? [      // 有连线时只占一行；全部名字在任务详情里
    h('div', { class: 'nr one', title: tx('ui.waitingFor', { what: before.map((p) => titles.get(p)).join(tx('ui.list')) }) }, h('span', null, tx('ui.waitingPrefix').trim()), name(before[0]),
      before.length > 1 && h('span', { class: 'gap' }, tx('ui.ellipsis')), before.length > 1 && h('button', { class: 'who n', type: 'button', 'data-focus': 'more:' + t.key, 'aria-label': tx('ui.seeAllWaits', { n: before.length, title: t.title }), onclick: () => go({ space, task: t.key }) }, tx('ui.moreWaits', { n: before.length, more: before.length - 1 }))),
    more.length > 0 && h('div', { class: 'nr ext' }, more.map((x, i) => [i > 0 && tx('ui.comma'), x]))] : null;
  return h('div', { class: 'node' + (held || t.state === 'paused' ? ' held' : ''), 'data-node': t.key, tabindex: '0', role: 'group', 'aria-label': t.title, 'data-focus': 'node:' + t.key },
    h('div', { class: 'nh' }, stIcon(kind), h('button', { class: 'tt', type: 'button', 'data-focus': 'row:' + t.key, onclick: () => go({ space, task: t.key }) }, h('span', { class: 'clamp2' }, t.title)),
      isNew(tkey(space, t.key), t.seq) && newDot()),
    h('div', { class: 'nm' }, h('span', { class: 'lk' }), t.group && h('span', { class: 'ntag group' }, t.group), prBadge(t, true), blocksNode(t),
      asking && h('span', { class: 'ntag need' }, tx('ui.yourCall')),
      t.state === 'paused' && h('span', { class: 'ntag strong' }, tx('ui.onHold')), t.state === 'planned' && h('span', { class: 'ntag' }, tx('state.planned')),
      held && h('span', { class: 'ntag strong' }, tx('ui.heldBy', { what: held.join(tx('ui.list')) })),
      G.loops.includes(t.key) && h('span', { class: 'ntag bad' }, tx('ui.loop')),
      (t.unknown || []).length > 0 && h('span', { class: 'ntag bad' }, tx('ui.unknownWait'))),
    now ? h('p', { class: 'ns clamp2' }, sr(tx('ui.now')), now)
      : before.length > 0 && (t.stage || '').trim() && h('p', { class: 'ns clamp2' }, sr(tx('ui.stage')), t.stage.trim()),      // 有前置的卡没现状时也退回短进度
    side && h('div', { class: 'nr' }, side), short,
    st.late.map((m) => h('div', { class: 'late' }, h('p', { class: 'say' }, m.text), stateNodes(m))),
    st.lost.map(factLine), mmNode(st.card));
}
const depSig = (t, space, shared, G) => JSON.stringify([t.title, t.state, t.display_state, t.activity, t.status, t.stage, waitText(t), t.waits, t.pr_waits, t.cleared, t.waits_for, t.ready, t.passed, t.unknown, t.blocks, t.group,
  prSig(t), (t.decisions || []).map((d) => d.status), (t.messages || []).filter((m) => m.unseen_overdue).map((m) => [m.id, mem.copied[m.id] ? 1 : 0]), t.mismatches, shared.map((m) => [m.text, isLoud(m)]), t.facts.filter(lostFact).map((f) => [f.name, f.reply]),
  G.held[t.key], G.loops.includes(t.key), isNew(tkey(space, t.key), t.seq), WIDE.matches]);
/* 从一张卡沿着线能走到的全部卡 */
function walk(G, from, up) {
  const seen = new Set(), stack = [from];
  while (stack.length) {
    const at = stack.pop();
    for (const [p, c] of G.edges) { const [here, there] = up ? [c, p] : [p, c]; if (here === at && !seen.has(there)) { seen.add(there); stack.push(there); } }
  }
  seen.delete(from);
  return seen;
}
/* 悬停、聚焦、点选的那张：上游下游点亮并写明关系，其余变淡。只改样式，不重画 */
function paintDeps() {
  const root = document.querySelector('.dep'), G = graphNow();
  if (!root || !G) return;
  const k = mem.hov || mem.sel, up = k ? walk(G, k, true) : new Set(), down = k ? walk(G, k, false) : new Set();
  root.querySelector('.dep-board').classList.toggle('lit', !!k);
  const direct = (a, b) => G.edges.some(([p, c]) => p === a && c === b);
  for (const n of root.querySelectorAll('.node')) {
    const x = n.dataset.node;
    const rel = !k ? '' : x === k ? 'sel' : direct(x, k) ? 'pre' : direct(k, x) ? 'next' : up.has(x) ? 'up' : down.has(x) ? 'down' : 'dim';
    n.dataset.rel = rel;
    n.setAttribute('aria-current', String(x === mem.sel));
    n.querySelector('.lk').textContent = named('rel')[rel] || '';
  }
  for (const path of root.querySelectorAll('path[data-from]')) {
    const { from, to } = path.dataset;
    path.setAttribute('class', !k ? '' : up.has(from) && (to === k || up.has(to)) ? 'up' : down.has(to) && (from === k || down.has(from)) ? 'down' : 'dim');
  }
}
function drawEdges() {
  const root = document.querySelector('.dep'), G = graphNow();
  if (!root || !G) return;
  const svg = root.querySelector('svg'), cols = root.querySelector('.dep-cols');
  svg.replaceChildren();
  if (!WIDE.matches) return;
  const base = cols.getBoundingClientRect(), box = (k) => { const e = cols.querySelector('[data-node="' + CSS.escape(k) + '"]'); return e && e.getBoundingClientRect(); };
  svg.setAttribute('width', cols.scrollWidth); svg.setAttribute('height', cols.scrollHeight);
  const paused = new Set(S.space[route().space].tasks.filter((t) => t.state === 'paused').map((t) => t.key));
  for (const [from, to] of G.edges) {
    const a = box(from), b = box(to);
    if (!a || !b) continue;
    const x1 = a.right - base.left, y1 = a.top + a.height / 2 - base.top, x2 = b.left - base.left, y2 = b.top + b.height / 2 - base.top, d = Math.max(24, (x2 - x1) / 2);
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', `M${x1} ${y1}C${x1 + d} ${y1} ${x2 - d} ${y2} ${x2} ${y2}`);
    path.dataset.from = from; path.dataset.to = to;
    if (paused.has(from) || G.held[from]) path.setAttribute('stroke-dasharray', '5 4');      // 搁置往下传的线画虚线
    svg.append(path);
  }
}
/* 哪一头还有内容就在哪一头加渐变；整张图放不下时在上面说一声（放得下时步数照旧写在下面） */
function depEnds() {
  const root = document.querySelector('.dep'), G = graphNow();
  if (!root || !G) return;
  const b = root.querySelector('.dep-board'), left = b.scrollLeft > 1, right = b.scrollWidth - b.clientWidth - b.scrollLeft > 1;
  for (const row of root.querySelectorAll('.nr.one')) { const b1 = row.querySelector('.who'); row.classList.toggle('cut', b1.scrollWidth > b1.clientWidth); }
  root.querySelector('.dep-frame').classList.toggle('more-left', left);
  root.querySelector('.dep-frame').classList.toggle('more-right', right);
  const steps = G.columns.length ? tx('ui.longest', { n: G.columns.length }) : tx('ui.noDeps');
  root.querySelector('.dep-hint').textContent = left || right ? steps + ' · ' + (right ? tx('ui.scrollRight') : tx('ui.scrollLeft')) : '';
  root.querySelector('.dep-foot').textContent = [!(left || right) && steps, G.done && tx('ui.doneHidden', { n: G.done })].filter(Boolean).join(' · ');
}
/* 容器只建一次，换卡不换容器：横向滚动和选中都留着 */
function depShell() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const board = h('div', { class: 'dep-board' }, svg, h('div', { class: 'dep-cols' }));
  board.addEventListener('scroll', depEnds, { passive: true });
  const sized = new ResizeObserver(depEnds);      // 窗口缩放、字体到位、详情关掉后滚动条回来，都只看图的尺寸
  sized.observe(board); sized.observe(board.lastElementChild);
  const root = h('section', { class: 'dep', 'aria-label': tx('ui.deps') }, h('p', { class: 'dep-hint' }), h('div', { class: 'dep-frame' }, board), h('p', { class: 'dep-foot' }), h('div', { class: 'dep-rest' }));
  const nodeOf = (e) => e.target.closest('.node');
  const hover = (k) => { if (k !== mem.hov) { mem.hov = k; paintDeps(); } };
  root.addEventListener('click', (e) => {
    if (e.target.closest('button,a') || String(getSelection())) return;      // 任务名、PR 照旧打开；只有卡面管选中
    const n = nodeOf(e);
    mem.sel = n && mem.sel !== n.dataset.node ? n.dataset.node : null;
    const G = graphNow(); mem.selCol = G && mem.sel ? G.columns.findIndex((c) => c.includes(mem.sel)) : null;
    mem.hov = null; paintDeps();
  });
  root.addEventListener('keydown', (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target.classList.contains('node')) { e.preventDefault(); e.target.click(); } });
  root.addEventListener('pointerover', (e) => { if (e.pointerType === 'mouse') hover(nodeOf(e) ? nodeOf(e).dataset.node : null); });
  root.addEventListener('pointerleave', () => hover(null));
  root.addEventListener('focusin', (e) => { if (e.target.classList.contains('node') && e.target.matches(':focus-visible')) hover(e.target.dataset.node); });
  root.addEventListener('focusout', (e) => { if (!root.contains(e.relatedTarget)) hover(null); });
  /* 露出一半的卡浏览器不会自己滚过去。只认 Tab：刷新重建时归还焦点不该把图拽走 */
  root.addEventListener('keyup', (e) => { if (e.key === 'Tab' && nodeOf(e)) nodeOf(e).scrollIntoView({ block: 'nearest', inline: 'nearest' }); });
  return root;
}
/* 没有连线的分两堆：要他出面的、进行中的一行一件摊开；其余（未开工、搁置）收进折叠条 */
const splitLone = (lone, urgent) => [[...lone.filter(urgent), ...lone.filter((t) => !urgent(t) && t.state === 'active')], lone.filter((t) => !urgent(t) && t.state !== 'active')];
/* 摊开的用列表页的任务行：要他出面的排最前，其余按分组排，组名只轻轻带一行 */
function loneItems(space, sp, shown) {
  const names = sp.groups.map((g) => g.name), at = (t) => (t.group ? names.indexOf(t.group) : -1);
  const full = (t) => rowState(t, sharedOf(sp, t.key)).full, urgent = shown.filter(full), rest = shown.filter((t) => !full(t)).sort((a, b) => at(a) - at(b));
  const row = (t) => { const shared = sharedOf(sp, t.key); return { key: 't:' + t.key, sig: rowSig(t, space, shared), build: () => taskRow(t, space, shared, true) }; };
  return urgent.map(row).concat(rest.flatMap((t, i) => (t.group && (i === 0 || rest[i - 1].group !== t.group)
    ? [{ key: 'g:' + t.group, sig: t.group, build: () => h('div', { class: 'gsub' }, t.group) }, row(t)] : [row(t)])));
}
function renderDeps(space, sp) {
  const G = sp.graph, byKey = new Map(sp.tasks.map((t) => [t.key, t]));
  mount($('#grid2'), [{ key: 'dep', sig: 'dep:' + space, build: depShell }]);
  const root = $('#grid2').querySelector(':scope > [data-key="dep"]'), cols = root.querySelector('.dep-cols'), rest = root.querySelector('.dep-rest');
  const gone = (k) => k && (!byKey.has(k) || byKey.get(k).state === 'done');
  if (gone(mem.sel)) mem.sel = null;
  if (gone(mem.hov)) mem.hov = null;
  const active = document.activeElement, focused = active && root.contains(active) ? active.getAttribute('data-focus') : null;
  const focusedAt = focused && active.closest('.node') && active.closest('.node').dataset.node;
  const node = (k) => { const t = byKey.get(k), shared = sharedOf(sp, k); return { key: 'n:' + k, sig: depSig(t, space, shared, G), build: () => depNode(t, space, shared, G) }; };
  const head = (key, text, n) => ({ key, sig: text + n, build: () => h('h2', { class: 'dep-h' }, text, h('span', null, n)) });
  mount(cols, G.columns.map((col, i) => ({ key: 'c' + i, sig: 'col', build: () => h('div', { class: 'dep-col' }) })));
  G.columns.forEach((col, i) => {
    const kindOf = (k) => (i > 0 ? 'step' : byKey.get(k).state === 'paused' ? 'paused' : G.loops.includes(k) ? 'loop' : G.outside.includes(k) ? 'out' : 'ready');
    const items = [['ready', tx('ui.colReady')], ['out', tx('ui.colOutside')], ['paused', tx('ui.colHeld')], ['loop', tx('ui.loop')], ['step', tx('ui.step', { n: i + 1 })]].flatMap(([kind, text]) => {
      const keys = col.filter((k) => kindOf(k) === kind);
      return keys.length ? [head('h-' + kind, text, keys.length), ...keys.map(node)] : [];
    });
    mount(cols.querySelector(':scope > [data-key="c' + i + '"]'), items);
  });
  const [shown, calm] = splitLone(G.lone.map((k) => byKey.get(k)), (t) => rowState(t, sharedOf(sp, t.key)).full);
  const open = mem.loneOpen.has(space) || calm.some((t) => t.key === mem.sel);
  const grid = (key) => ({ key, sig: 'grid', build: () => h('div', { class: 'dep-grid' }) });
  mount(rest, [shown.length && head('h-lone', tx('ui.colLone'), shown.length), shown.length && { key: 'u', sig: 'list', build: () => h('div', { class: 'grp' }) }, calm.length && { key: 'f', sig: JSON.stringify([open, calm.map((t) => [t.title, isNew(tkey(space, t.key), t.seq)])]),
    build: () => h('div', { class: 'queue dep-lone' }, h('button', { class: 'qsum', type: 'button', 'aria-expanded': String(open), 'data-focus': 'lone',
      onclick: () => { if (open) { mem.sel = null; mem.loneOpen.delete(space); } else mem.loneOpen.add(space); render(); } },
      h('b', null, tx('ui.lone', { n: calm.length })), calm.map((t, i) => h('span', null, t.title, i < calm.length - 1 && tx('ui.semi'))), h('span', { class: 'chev', 'aria-hidden': 'true' }))) },
    open && calm.length && grid('c')].filter(Boolean));
  if (shown.length) mount(rest.querySelector(':scope > [data-key="u"]'), loneItems(space, sp, shown));
  const folded = rest.querySelector(':scope > [data-key="c"]');
  if (folded) mount(folded, calm.map((t) => node(t.key)));
  if (focused && !root.contains(document.activeElement)) {      // 原来那个按钮没了（写法换了、前置少了）：落在这张卡上
    const e = root.querySelector('[data-focus="' + CSS.escape(focused) + '"]') || (focusedAt && root.querySelector('[data-node="' + CSS.escape(focusedAt) + '"]'));
    if (e) e.focus({ preventScroll: true });
  }
  drawEdges(); paintDeps(); depEnds();
  /* 选中的卡刷新后换了列：滚回视野里 */
  const at = mem.sel ? G.columns.findIndex((c) => c.includes(mem.sel)) : null;
  if (mem.sel && mem.selCol != null && at !== mem.selCol) { const e = root.querySelector('[data-node="' + CSS.escape(mem.sel) + '"]'); if (e) e.scrollIntoView({ block: 'nearest', inline: 'nearest' }); }
  mem.selCol = at;
}
function looseCard(sp) {
  const card = h('article', { class: 'card plain need', 'data-loose': '1' });
  card.append(h('div', { class: 'row' }, h('span', { class: 'st need' }, icon('ask')), h('h3', { class: 'title' }, sp.name)));
  sp.decisions.forEach((d) => card.append(decBlock(d, 'card')));
  return card;
}

/* ---------- 保持页面稳定：只换变了的卡，保住正在输入的字和焦点 ---------- */
function snap(el) { return { k: el.getAttribute('data-focus'), s: el.selectionStart, e: el.selectionEnd }; }
function restore(root, f) {
  if (!f || !f.k) return;
  const el = root.querySelector('[data-focus="' + CSS.escape(f.k) + '"]'); if (!el) return;
  el.focus({ preventScroll: true }); try { if (f.s != null) el.setSelectionRange(f.s, f.e); } catch { /* 不支持选区的控件 */ }
}
function mount(box, items) {
  const old = new Map([...box.children].map((c) => [c.dataset.key, c]));
  const want = [];
  for (const it of items) {
    let el = old.get(it.key);
    if (!el || el.dataset.sig !== it.sig) {
      const ae = document.activeElement, f = el && ae && el !== ae && el.contains(ae) ? snap(ae) : null;
      const n = it.build(); n.dataset.key = it.key; n.dataset.sig = it.sig;
      if (el) el.replaceWith(n);
      el = n; if (f) restore(n, f);
    }
    want.push(el);
  }
  for (const c of [...box.children]) if (!want.includes(c)) c.remove();
  want.forEach((el, i) => { if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null); });
}
const decSig = (ds) => (ds || []).map((d) => [mem.busy['a:' + d.id] ? 1 : 0, mem.err['a:' + d.id] ? mem.err['a:' + d.id].msg + mem.err['a:' + d.id].what : '', mem.copied[d.id] ? 1 : 0,
  mem.noteOpen.has(d.id) ? 1 : 0, mem.reopen.has(d.id) ? 1 : 0, mem.edit.has(d.id) ? 1 : 0]);
const uiSig = (...keys) => keys.map((k) => [mem.busy[k] ? 1 : 0, mem.err[k] ? mem.err[k].msg : '']);
const minute = () => Math.floor(nowSec() / 60);
function isIdle() {
  const ae = document.activeElement, typing = ae && /^(INPUT|TEXTAREA)$/.test(ae.tagName) && ae.value;
  return mem.force || (Date.now() - mem.lastTouch > 20000 && !typing);
}
/* 首页顺序按接口的来；手指刚碰过或正在输入时，已有的卡不换位置，新的排在后面，安静 20 秒后再按接口排 */
function layout(rk, items, idle) {
  const apiKeys = items.map((i) => i.key), by = new Map(items.map((i) => [i.key, i])), prev = mem.order[rk];
  const keys = !prev || idle ? apiKeys : prev.filter((k) => apiKeys.includes(k)).concat(apiKeys.filter((k) => !prev.includes(k)));
  mem.order[rk] = keys;
  return keys.map((k) => by.get(k));
}

/* ---------- 页面 ---------- */
function banner() {
  const b = $('#banner');
  if (!S.fail) { b.textContent = ''; return; }
  b.textContent = S.fail.status === 0 || !S.fail.status
    ? (S.spaces ? tx('ui.offlineStale', { time: fmtTime(S.at) }) : tx('ui.offlineDot'))
    : tx('ui.serverError', { msg: S.fail.msg }) + (S.spaces ? tx('ui.staleTail', { time: fmtTime(S.at) }) : '');
}
/* 刷新带来新的“要你定”，而他正在输入或刚碰过：顶部出一条，点了再重排 */
function renderNewBar(n, onclick) {
  const box = $('#newbar'), sig = String(n);
  if (box.dataset.sig === sig) return; box.dataset.sig = sig;
  box.replaceChildren(...(n ? [h('button', { class: 'newbar', type: 'button', onclick }, h('span', null, tx('ui.newDecisions', { n })), h('span', { 'aria-hidden': 'true' }, '›'))] : []));
}
/* 空间页的版面。和 layout 一样：刚碰过或正在输入时，组和行都不挪，新来的排在后面。
 * moved 是冻结期间新冒出来、还没排到该在的位置的“要你定”。 */
function arrange(rk, sp, idle) {
  const need = sp.tasks.filter((t) => t.decisions.some((d) => d.status === 'open')).map((t) => t.key);
  const want = { blocks: sp.groups.map((g) => ({ name: g.name, rows: g.tasks, closed: g.closed })), queued: sp.queued };
  const prev = mem.order[rk];
  if (!prev || idle) { mem.order[rk] = { ...want, need: new Set(need) }; return { ...want, moved: [] }; }
  const alive = new Set(sp.tasks.map((t) => t.key)), stay = (keys) => keys.filter((k) => alive.has(k));
  const blocks = prev.blocks.map((b) => ({ name: b.name, rows: stay(b.rows), closed: stay(b.closed) })), queued = stay(prev.queued);
  const placed = new Set([...blocks.flatMap((b) => [...b.rows, ...b.closed]), ...queued]);
  const add = (to, keys) => to.push(...keys.filter((k) => !placed.has(k)));
  for (const w of want.blocks) {
    let b = blocks.find((x) => x.name === w.name);
    if (!b) blocks.push(b = { name: w.name, rows: [], closed: [] });
    add(b.rows, w.rows); add(b.closed, w.closed);
  }
  add(queued, want.queued);
  const shown = blocks.filter((b) => b.rows.length || b.closed.length);
  mem.order[rk] = { blocks: shown, queued, need: prev.need };
  const spot = (list, k) => { const i = list.findIndex((b) => b.rows.includes(k)); return i < 0 ? '' : i + ':' + list[i].rows.indexOf(k); };
  return { blocks: shown, queued, moved: need.filter((k) => !prev.need.has(k) && spot(shown, k) !== spot(want.blocks, k)) };
}
/* 点“看一下”：按接口的顺序重排，回到页面最上面，“全部空间”完整露出 */
function showNew() { mem.force = true; render(); mem.force = false; requestAnimationFrame(() => window.scrollTo(0, 0)); }

function renderHome() {
  const idle = isIdle();
  if (idle) mem.freshHome.clear();
  const all = S.spaces.unassigned || [], lost = all.filter(hasLoud), calm = all.filter((f) => !hasLoud(f));
  mount($('#head'), [{ key: 'h', sig: JSON.stringify([calm.map(sessionSig), mem.peek.has('home'), minute()]), build: () => headNode('home', [h('h1', null, tx('ui.spaces'))], sessionNotes(calm)) }]);
  const spaces = S.spaces.spaces;
  const items = spaces.map((sp) => ({ key: 's:' + sp.name, sig: JSON.stringify([sp, fmtTime(sp.summary_at), isNew('s:' + sp.name, sp.seq), composing(sp.name), uiSig('m:' + spaceDraft(sp.name))]), build: () => spaceCard(sp) }));
  if (lost.length) {   // 未归类会话排在有待定的空间之后、普通空间之前
    let at = 0; spaces.forEach((sp, i) => { if (sp.pending_count > 0) at = i + 1; });
    items.splice(at, 0, ...lost.map((f) => ({ key: 'f:' + f.name, sig: cardSig(f), build: () => sessionCard(f) })));
  }
  mount($('#grid'), layout('home', items, idle));
  mount($('#grid2'), []); mount($('#sm'), []); mount($('#more'), []); mount($('#foot'), []); mount($('#queue'), []);
  const n = [...mem.freshHome].filter((x) => spaces.some((s) => s.name === x)).length;
  renderNewBar(n, showNew);
  if (!items.length) mount($('#more'), [{ key: 'e', sig: 'e', build: () => h('p', { class: 'empty' }, tx('ui.noSpaces')) }]);
}
/* 没挂到任务的会话：有要他出面的才出卡，其余收进标题旁的小标志 */
const sessionSig = (f) => [f.name, f.link, sessText(f), f.reply, f.question, f.deletable, f.digest];
const sessionNotes = (list) => list.map((f) => sessionBlock(f, true));
/* 页面标题一行；notes 是归不到任何一行的情况。给了 back 的（空间页）：返回和标题并排，rest 跟在后面 */
function headNode(key, title, notes, back, ...rest) {
  let tipBox = null;
  if (notes.length) {
    const flag = flagBtn(key, tx('ui.sessionsTitle'), 'flag:' + key);
    flag.setAttribute('data-tip-anchor', key); tipWire(flag, key);
    title = h('div', { class: 'htitle' }, title, flag); tipBox = tipNode(key, tx('ui.sessionsTitle'), notes);
  }
  if (!back) return h('header', { class: 'head' }, h('div', { class: 'hline' }, title, pageMenu()), tipBox);
  return h('header', { class: 'head sp' }, h('div', { class: 'hmain' }, back, title), tipBox, rest);
}
function smNode(name, list) {
  return h('div', { class: 'sm' }, list.map((s) => h('div', { class: 'smr' },
    mmText(s),
    (s.tasks || []).length > 0 && h('span', { class: 'smt' }, s.tasks.map((t) => h('button', { type: 'button', onclick: () => go({ space: name, task: t.key }) }, t.title))))));
}
function toMessageBox() {
  const box = document.querySelector('#foot textarea');
  if (box) { box.scrollIntoView({ block: 'center' }); box.focus({ preventScroll: true }); }
}
function renderSpace(r) {
  const name = r.space, sp = S.space[name], entry = S.spaces.spaces.find((x) => x.name === name);
  if (!sp) {
    for (const id of ['#sm', '#grid', '#grid2', '#foot', '#queue', '#more']) mount($(id), []);
    if (S.missing['s:' + name]) mount($('#head'), [{ key: 'h0', sig: 'x', build: () => h('header', { class: 'head' }, h('button', { class: 'crumb', type: 'button', onclick: up }, icon('back'), tx('ui.allSpaces')), h('p', { class: 'empty' }, tx('ui.noSuchSpace'))) }]);
    renderNewBar(0); return;
  }
  markSeen('s:' + name, sp.seq);
  const idle = isIdle();
  const stats = [];      // 几件要你定不在这里说：下面的黄色区已经说了
  if (entry && entry.mismatches) stats.push(h('span', { class: 'bad' }, tx('ui.needLook', { n: entry.mismatches })));
  const unbound = sp.unassigned || [], calm = unbound.filter((f) => !hasLoud(f)), known = new Set(unbound.map((f) => f.name));
  const orphan = (sp.session_mismatches || []).filter((m) => !isLoud(m) && !(m.tasks || []).length && !known.has(m.session));
  const hk = 's:' + name;
  mount($('#head'), [{ key: 'h:' + name, sig: JSON.stringify([sp.name, sp.intro, sp.summary, sp.summary_at, stats.map((n) => n.textContent), calm.map(sessionSig), orphan, mem.peek.has(hk), minute(), !!sp.graph, mem.view, sp.owner_link]), build: () => headNode(hk,
    [h('h1', null, sp.name, infoBtn(sp))], sessionNotes(calm).concat(orphan.map((m) => h('p', { class: 'note' }, m.text))),
    h('button', { class: 'back', type: 'button', title: tx('ui.allSpaces'), 'aria-label': tx('ui.allSpaces'), 'data-focus': 'back', onclick: up }, icon('back')),
    h('div', { class: 'htools' }, h('button', { class: 'chat', type: 'button', 'data-focus': 'leave', onclick: toMessageBox }, tx('ui.message')), chatLink(name, 'chat'), viewSwitch(sp), pageMenu()), (sp.summary || stats.length > 0) && h('div', { class: 'hsub' }, sp.summary && summaryLine(sp, null), stats.length > 0 && h('div', { class: 'corner' }, dots(stats)))) }]);
  const sm = (sp.session_mismatches || []).filter(isLoud);
  mount($('#sm'), sm.length ? [{ key: 'sm', sig: JSON.stringify(sm), build: () => smNode(name, sm) }] : []);
  const closedAsking = depsOn(sp) ? sp.tasks.filter((t) => t.state === 'done' && rowState(t, sharedOf(sp, t.key)).full) : [];
  mount($('#grid'), [sp.decisions.length && { key: 'loose', sig: JSON.stringify([sp.decisions, decSig(sp.decisions)]), build: () => looseCard(sp) },
    ...closedAsking.map((t) => ({ key: 'closed:' + t.key, sig: rowSig(t, name, sharedOf(sp, t.key)), build: () => h('article', { class: 'card plain need' }, taskRow(t, name, sharedOf(sp, t.key))) }))].filter(Boolean));
  const dk = spaceDraft(name), msgs = (sp.done_messages || []).concat(sp.loose_messages || []).sort((a, b) => a.at - b.at);
  mount($('#foot'), [{ key: 'sm:' + name, sig: JSON.stringify([msgs, sp.reach, uiSig('m:' + dk)]),
    build: () => h('section', { class: 'inpage' }, reachNote(sp.reach), msgBox(msgs, name, null, dk, tx('ui.messageSpace'))) }]);
  if (depsOn(sp)) {       // 依赖视图：要你定的空间级事项照旧在上面，排队行回列表看
    mount($('#queue'), []); renderNewBar(0); renderDeps(name, sp);
    return;
  }
  const L = arrange('space:' + name, sp, idle), byKey = new Map(sp.tasks.map((t) => [t.key, t]));
  const cards = L.blocks.map((b) => ({ key: 'g:' + b.name, sig: 'g', build: () => h('section', { class: 'grp', 'data-group': b.name }) }));
  const out = unbound.filter(hasLoud);
  cards.push(...out.map((f) => ({ key: 'f:' + f.name, sig: cardSig(f), build: () => sessionCard(f) })));
  mount($('#grid2'), cards);
  /* 组卡本身不重建，里面逐行换：别的行变了，正在打字的这一行不动 */
  L.blocks.forEach((b) => {
    const now = sp.groups.find((g) => g.name === b.name) || { done: 0, total: 0 };
    const g = { name: b.name, done: now.done, total: now.total, closed: b.closed };
    const open = mem.closedOpen.has(name + '\u0001' + b.name);
    const rowItem = (k) => {
      const t = byKey.get(k), shared = sharedOf(sp, k);
      return { key: 't:' + k, sig: rowSig(t, name, shared), build: () => taskRow(t, name, shared) };
    };
    const tucked = tuckedIn(sp, name, b.rows);
    const rows = b.rows.filter((k) => !tucked.includes(k)).concat(open ? b.closed : []).map(rowItem);
    const head = g.name || g.done ? [{ key: 'gh', sig: JSON.stringify([g, open]), build: () => groupHead(name, g) }] : [];
    const list = tucked.map((k) => byKey.get(k)), shown = mem.waitOpen.has(name + '\u0001' + b.name);
    const waits = list.length ? [{ key: 'waits', sig: JSON.stringify([shown, list.map((t) => [t.key, whoText(t), sp.tucked[t.key], isNew(tkey(name, t.key), t.seq), prSig(t)])]),
      build: () => waitsHead(name, b.name, list, sp.tucked) }].concat(shown ? tucked.map(rowItem) : []) : [];
    mount($('#grid2').querySelector(':scope > [data-key="' + CSS.escape('g:' + b.name) + '"]'), head.concat(rows, waits));
  });
  const queued = L.queued.map((k) => byKey.get(k));
  mount($('#queue'), queued.length ? [{ key: 'q', sig: JSON.stringify([queued, mem.queueOpen.has(name), queued.map((t) => [isNew(tkey(name, t.key), t.seq), sharedOf(sp, t.key)])]),
    build: () => queueNode(name, queued, sp) }] : []);
  renderNewBar(L.moved.length, showNew);
}
/* line：单行起步，点开或写了字才变高 */
function msgBox(msgs, space, task, dk, line) {
  const key = 'm:' + dk, busy = !!mem.busy[key], failed = !!mem.err[key];
  const list = h('div', { class: 'msgs' + (msgs.length ? '' : ' hidden') }, msgs.map((m) => {
    const me = m.by === BY;
    return h('div', { class: 'msg ' + (me ? 'me' : 'agent') }, h('div', { class: 'b' }, m.text),
      me ? stateNodes(m) : h('div', { class: 'm' }, dots([m.by, fmtTime(m.at)])));
  }));
  const ta = h('textarea', { 'data-focus': 'msg:' + dk, 'aria-label': tx('ui.message'), maxlength: '2000', placeholder: line || null });
  ta.value = mem.drafts[dk] || '';
  const btn = h('button', { class: 'btn', type: 'button', disabled: busy || !ta.value.trim(), onclick: () => sendMessage(space, task, dk) }, failed ? tx('ui.sendRetry') : tx('ui.send'));
  ta.addEventListener('input', () => { mem.drafts[dk] = ta.value; btn.disabled = !ta.value.trim() || !!mem.busy[key]; });
  ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing && ta.value.trim()) sendMessage(space, task, dk); });
  const box = h('div', { class: 'msgbox' + (line ? ' line' : '') }, ta, errNode(key, true), h('div', { class: 'rowbtn' }, btn));
  /* 点开就不随失焦缩回：缩回会让页面变短，点别处的那一下落空 */
  ta.addEventListener('focus', () => box.classList.add('open'));
  return h('div', null, list, box);
}

/* ---------- 任务详情 ---------- */
/* 多出来的 rest 条收在按钮后面；括号里是剩余条数（接口的变化只给最近 50 条，不说“全部”） */
function moreBtn(set, key, focus, rest, label, text = tx('ui.countMore', { label, n: rest })) {
  const open = set.has(key);
  return rest > 0 && h('button', { class: 'linkbtn', type: 'button', 'data-focus': focus, 'aria-expanded': String(open), onclick: toggle(set, key) }, open ? tx('ui.collapse') : text);
}
/* PR 变化只留合入、关闭、CI 失败、CI 通过。old、new 是后端写的固定值“状态 CI”（core.py 的 report_prs）；
 * 状态取值见 wording.py 的 PR_READ，CI 的各种原词见 wording.py 的 CI 表 */
const CI_PASSED = ['passed', 'success', 'pass', 'neutral'];
const CI_FAILED = ['failed', 'failure', 'fail', 'error', 'timed_out', 'action_required', 'startup_failure'];
function prNews(c) {
  const read = (v) => { const [state, ci] = String(v || '').toLowerCase().split(' '); return { state, ci: CI_PASSED.includes(ci) ? 'passed' : CI_FAILED.includes(ci) ? 'failed' : '' }; };
  const now = read(c.new), was = read(c.old);
  return ((now.state === 'merged' || now.state === 'closed') && now.state !== was.state) || (!!now.ci && now.ci !== was.ci);
}
function drawerSig(r, d) {
  if (!d) return JSON.stringify(['wait', !!S.fail, S.missing['t:' + r.space + '\u0001' + r.task]]);
  return JSON.stringify([d, !!S.fail, decSig(d.decisions), uiSig('m:' + r.space + '/' + r.task), (d.messages || []).map((m) => mem.copied[m.id] ? 1 : 0), mem.moreChanges.has(r.space + '/' + r.task), mem.moreDone.has(r.space + '/' + r.task), mem.recent[r.space + '\u0001' + r.task] ? 1 : 0, minute()]);
}
function buildDrawer(r, t) {
  const root = h('div', null);
  const spaceName = r.space;
  root.append(h('div', { class: 'dh' }, h('button', { class: 'crumb', type: 'button', onclick: up }, icon('back'), tx('ui.back')),
    h('span', { class: 'where', 'data-space': spaceName, 'data-title': t ? t.title : '' }, spaceName), h('button', { class: 'x', type: 'button', 'aria-label': tx('ui.close'), onclick: up }, icon('x'))));
  if (S.fail) root.append(h('div', { class: 'dbanner' }, S.fail.status ? tx('ui.serverError', { msg: S.fail.msg }) : tx('ui.offlineStale', { time: fmtTime(S.at) })));
  if (!t) return root;
  root.append(h('h2', null, t.title));
  const ds = t.display_state;
  /* 下面 PR 区已经有的链接，顶部不重复 */
  const below = new Set((t.pr_facts || []).map((p) => p.url));
  root.append(h('div', { class: 'chips' }, h('span', { class: 'chip state' }, DS_TEXT[ds] || STATE_TEXT[t.state] || ''), chatLink(spaceName, 'dchat'),
    (t.prs || []).filter((u) => !below.has(u)).map((u) => focusKey(linkOr('PR ' + prNum(u), u, 'chip'), 'chip:' + u))));
  const sec = (label, ...kids) => { const k = kids.flat(Infinity).filter(Boolean); if (!k.length) return; root.append(h('span', { class: 'lab2' }, label), ...k); };
  const live = (t.decisions || []).filter((d) => ['open', 'saved', 'seen'].includes(d.status));
  /* 撤回的是问法不好、换了新问题重问的，整张不出现。处理过的新的在前 */
  const doneList = (t.decisions || []).filter((d) => d.status === 'processed').sort((a, b) => (b.done_at || 0) - (a.done_at || 0));
  if (live.length) root.append(h('div', { class: 'stack' }, live.map((d) => decBlock(d, 'detail'))));
  const wait = whoNode(t, r.space) || waitText(t), mark = (c) => h('i', { 'aria-hidden': 'true' }, c);
  if (t.status || t.next || wait || t.needed_for) root.append(h('div', { class: 'now' },
    t.status && h('p', { class: 'ns' }, sr(tx('ui.now')), t.status),
    t.next && h('p', { class: 'nn' }, mark('→'), sr(tx('ui.next')), h('span', null, t.next)),
    wait && h('p', { class: 'nw' }, h('i', { 'aria-hidden': 'true' }, icon('hourglass')), sr(tx('ui.waitsOn')), h('span', null, wait)),
    t.needed_for && h('p', { class: 'nf' }, tx('ui.neededFor', { what: t.needed_for }))));
  const rel = (t.related_tasks || []).filter((o) => !openWaits(t).some((w) => w.key === o.key));      // “在等”里点过名的不重复
  /* 点名的 PR 合了、任务还没收口的前置：“在等”不列，依赖图上还画着线，这里要点得到 */
  for (const w of t.waits || []) if (w.done && !rel.some((o) => o.key === w.key) && ((S.space[r.space] || {}).tasks || []).some((x) => x.key === w.key && x.state !== 'done')) rel.push(w);
  sec(tx('ui.related'), rel.length > 0 && h('div', { class: 'rel' }, rel.map((o) => h('button', { type: 'button', onclick: () => go({ space: r.space, task: o.key }) }, o.title))));
  const mk = r.space + '/' + r.task;
  const allDone = mem.moreDone.has(mk);
  sec(tx('ui.pastDecisions'), doneList.length > 0 && h('div', null, h('div', { class: 'stack', style: 'margin-top:0' }, (allDone ? doneList : doneList.slice(0, 1)).map((d) => decBlock(d, 'detail'))),
    moreBtn(mem.moreDone, mk, 'done-more', doneList.length - 1, tx('ui.earlier'), tx('ui.earlierCount', { n: doneList.length - 1 }))));
  const facts = t.facts || [], prs = t.pr_facts || [], mm = t.mismatches || [];
  if (facts.length || prs.length || mm.length) {
    root.append(h('span', { class: 'lab2' }, facts.length && prs.length ? tx('ui.sessionsPrs') : prs.length && !facts.length && !mm.length ? 'PR' : tx('ui.sessions')));
    facts.forEach((f) => root.append(sessionBlock(f)));
    prs.forEach((p) => root.append(h('div', { class: 'fact' }, prRow(p), p.title && h('div', null, p.title))));
    if (mm.length) root.append(h('div', { class: 'fact' + (mm.some(isLoud) ? ' bad' : '') }, mm.map((m) => h('div', { class: 'mm' + (m.kind === 'maybe_lost' ? ' soft' : m.calm ? ' calm' : '') }, mmText(m)))));
  }
  /* 关键变化只留进展本身：整理动作、会话状态、拍板往来（上面已有）、下一步、和当前一样的现状都不列 */
  const ch = (t.changes || []).filter((c) => c.text && ((c.kind === 'pr' && prNews(c)) || c.kind === 'message' ||
    (c.kind === 'task' && ['created', 'state', 'stage', 'status', 'waiting_on', 'waits_for'].includes(c.field) && !(c.field === 'status' && c.new === t.status))));
  const more = mem.moreChanges.has(mk);
  sec(tx('ui.changes'), ch.length > 0 && h('div', null, h('ul', { class: 'tl' }, (more ? ch : ch.slice(0, 3)).map((c) =>
    h('li', null, h('span', { class: 't' }, fmtTime(c.at)), h('span', null, c.text)))),
    moreBtn(mem.moreChanges, mk, 'changes', ch.length - 3, tx('ui.moreChanges'))));
  const msgs = t.messages || [], mkey = 'm:' + mk;
  root.append(h('div', { class: 'msgsec', 'data-sig': JSON.stringify([msgs, uiSig(mkey), msgs.map((m) => mem.copied[m.id] ? 1 : 0), new Date(nowSec() * 1000).toDateString()]) },
    h('span', { class: 'lab2' }, tx('ui.message')), msgBox(msgs, r.space, r.task, mk)));
  return root;
}
function updWhere() {
  const d = $('#drawer'), h2 = d.querySelector('h2'), w = d.querySelector('.where'), dh = d.querySelector('.dh');
  if (!h2 || !w || !w.dataset.title) return;
  w.textContent = h2.getBoundingClientRect().bottom < dh.getBoundingClientRect().bottom ? w.dataset.title : w.dataset.space;
}
/* 会话心跳会让抽屉重画。留言区内容没变就原地留着，只换它前后的部分：正在打字（含输入法组字）的框不能挪动 */
function swapDrawer(d, fresh, same) {
  const root = same && d.firstElementChild, a = root && root.querySelector(':scope > .msgsec'), b = fresh.querySelector(':scope > .msgsec');
  if (!a || !b || a.dataset.sig !== b.dataset.sig) { d.replaceChildren(fresh); return; }
  for (const c of [...root.children]) if (c !== a) c.remove();
  const kids = [...fresh.children], i = kids.indexOf(b);
  a.before(...kids.slice(0, i)); a.after(...kids.slice(i + 1));
}
function renderDrawer(r) {
  const d = $('#drawer');
  if (!r.task) { closeDrawer(); return; }
  const t = S.task[r.space + '\u0001' + r.task] || null;
  const listed = S.space[r.space] && S.space[r.space].tasks.find((x) => x.key === r.task);
  if (t) markSeen(tkey(r.space, r.task), t.seq); else if (listed) markSeen(tkey(r.space, r.task), listed.seq);
  const sig = drawerSig(r, t) + '|' + r.space + '|' + r.task + '|' + ((S.space[r.space] || {}).owner_link || '');
  if (d.dataset.sig !== sig) {
    const keep = d.dataset.rk === r.space + '/' + r.task ? d.scrollTop : 0, ae = document.activeElement, f = ae && d.contains(ae) ? snap(ae) : null;
    swapDrawer(d, buildDrawer(r, t), d.dataset.rk === r.space + '/' + r.task); d.dataset.sig = sig; d.dataset.rk = r.space + '/' + r.task;
    d.scrollTop = keep; restore(d, f); updWhere();
  }
  d.classList.add('open'); d.setAttribute('aria-hidden', 'false'); $('#scrim').classList.add('on'); document.documentElement.classList.add('lock');
}
function closeDrawer() {
  const d = $('#drawer'); if (!d.classList.contains('open') && !d.dataset.rk) return;
  d.classList.remove('open'); d.setAttribute('aria-hidden', 'true'); delete d.dataset.sig; delete d.dataset.rk;
  $('#scrim').classList.remove('on'); document.documentElement.classList.remove('lock');
}

function render() {
  if (!TX['ui.title']) return;      // 词条还没到
  /* 按住鼠标、或输入法正在组字时先不画。组字的框丢了焦点就不算数：compositionend 没来也不会卡住 */
  if (mem.down || (mem.composing && document.activeElement === mem.composing)) { mem.dirty = true; return; }
  banner();
  const r = route(), rk = r.space || '';
  if (mem.rk !== rk) {            // 换了页面：清空重排
    mem.rk = rk; mem.order = {}; popHide(); tipHide();
    for (const id of ['#head', '#sm', '#grid', '#grid2', '#more', '#foot', '#queue']) $(id).replaceChildren();
    $('#newbar').dataset.sig = ''; $('#newbar').replaceChildren();
    mem.sel = null; mem.hov = null;
  }
  $('.page').classList.toggle('narrow', !!r.space && !depsOn(S.space[r.space]));       // 依赖视图要横着排，放宽
  if (S.spaces) { if (!r.space) renderHome(); else renderSpace(r); }
  renderSettings(false);
  if (r.task && S.spaces) renderDrawer(r); else if (r.archived && S.spaces) renderArchive(); else closeDrawer();
  fitOptions();
  document.title = (r.space ? r.space + ' · ' : '') + tx('ui.title');
  if (pop.btn && !document.contains(pop.btn)) popHide();
  tipPlace();
  if (mem.scrollErr) { const e = document.querySelector('[data-err="' + mem.scrollErr + '"]'); mem.scrollErr = null; if (e) { const b = e.parentElement && e.parentElement.querySelector('.rowbtn .btn'); (b || e).scrollIntoView({ block: 'nearest' }); } }
}

/* 两三个短选项一行放得下就并排，放不下照旧竖排。放不放得下只有量了才知道 */
function fitOptions() {
  for (const el of document.querySelectorAll('.opts.few')) {
    const w = el.clientWidth;
    // 宽度没变、也没撑出去就不再动：来回切换会让滚到底的页面跳一下。撑出去说明字变大了
    if (!w || (el.fitted === w && el.scrollWidth <= w)) continue;
    el.fitted = w;
    el.classList.add('row');
    if (el.scrollWidth > w) el.classList.remove('row');
  }
}
window.addEventListener('resize', fitOptions);

/* ---------- 启动 ---------- */
document.addEventListener('pointerdown', () => { mem.down = true; mem.lastTouch = Date.now(); }, true);
const catchUp = () => { if (mem.dirty) { mem.dirty = false; setTimeout(render, 0); } };      // 补画；仍被挡住的话 render 会重新记上
const released = () => { mem.down = false; catchUp(); };
const composed = (e) => { if (e.target === mem.composing) { mem.composing = null; catchUp(); } };
document.addEventListener('compositionstart', (e) => { mem.composing = e.target; }, true);
document.addEventListener('compositionend', composed, true);
document.addEventListener('focusout', composed, true);
document.addEventListener('pointerup', released, true); document.addEventListener('pointercancel', released, true);
document.addEventListener('keydown', (e) => { mem.lastTouch = Date.now(); if (e.key !== 'Escape') return;
  if (menu) { menuHide(true); return; }
  if (mem.settingsOpen) { setSettings(false); $('#gear').focus(); return; }
  if (tip.key) {
    const k = tip.key, box = tipBox(k), within = box && box.contains(document.activeElement);
    tipHide();
    if (within) { const b = [...document.querySelectorAll('[data-tip-of="' + CSS.escape(k) + '"]')].map((e) => (e.matches('button') ? e : e.querySelector('.tt'))).find(Boolean); if (b) b.focus(); }
    return;
  }
  if (pop.btn) { const b = pop.btn; popHide(); b.focus(); return; }
  if ($('#drawer').classList.contains('open')) up();
  else if (mem.sel) { mem.sel = null; mem.hov = null; paintDeps(); } }, true);
$('#scrim').addEventListener('click', up);
$('#drawer').addEventListener('scroll', updWhere, { passive: true });
$('#gear').append(icon('gear'));
$('#gear').addEventListener('click', () => setSettings(!mem.settingsOpen));
window.addEventListener('popstate', onRoute);
window.addEventListener('resize', () => { drawEdges(); paintDeps(); });
WIDE.addEventListener('change', () => render());      // 过了 900px，卡上“等谁”的写法要换
if (document.fonts) document.fonts.ready.then(() => { drawEdges(); paintDeps(); });
window.addEventListener('hashchange', () => { if (!history.state) history.replaceState({ d: 0 }, ''); onRoute(); });
window.addEventListener('pagehide', saveCursor);
const saveDrafts = () => store.set('tb.drafts', mem.drafts);
window.addEventListener('pagehide', saveDrafts);
let poll = null;
function startPoll() { stopPoll(); poll = setInterval(refresh, POLL_MS); }
function stopPoll() { if (poll) clearInterval(poll); poll = null; }
document.addEventListener('visibilitychange', () => { if (document.hidden) { stopPoll(); saveCursor(); saveDrafts(); } else { refresh(); startPoll(); } });
if (location.protocol === 'file:') {
  // 这时没有服务可问，两种语言都写上
  $('#head').replaceChildren(h('p', { class: 'empty' }, 'Open this through the Heimdl server. 要通过任务板服务打开，不能双击这个文件。'));
} else {
  if (!history.state) history.replaceState({ d: 0 }, '');
  boot();
}
async function boot() {
  for (;;) {
    try {
      const res = await fetch('/api/texts', { cache: 'no-store', signal: AbortSignal.timeout(8000) });
      const got = res.ok && await res.json();
      if (got && got.texts) { TX = got.texts; LANG = got.lang; break; }
    } catch { /* 和答得不对一样处理 */ }
    // 还不知道语言，两种都写上
    $('#head').replaceChildren(h('p', { class: 'empty' }, 'Cannot reach the server, retrying. 连不上服务，正在重试。'));
    await new Promise((ok) => setTimeout(ok, 2000));
  }
  $('#head').replaceChildren();
  document.documentElement.lang = LANG === 'zh' ? 'zh-CN' : 'en';
  $('#brand').textContent = document.title = tx('ui.title');
  $('#gear').setAttribute('aria-label', tx('ui.digestSettings')); $('#setp').setAttribute('aria-label', tx('ui.digestSettings'));
  $('#drawer').setAttribute('aria-label', tx('ui.taskDetails'));
  render(); refresh(); if (!document.hidden) startPoll();
}

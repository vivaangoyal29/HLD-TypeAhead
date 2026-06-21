'use strict';

/**
 * Frontend logic: debounced typeahead, keyboard navigation, search submission,
 * trending list, and loading/error states. No framework -- plain DOM so the
 * app runs with zero build step.
 */

const $ = (sel) => document.querySelector(sel);

const input = $('#search-input');
const searchBtn = $('#search-btn');
const list = $('#suggestions');
const hint = $('#hint');
const resultBox = $('#result');
const trendingList = $('#trending-list');
const refreshBtn = $('#refresh-trending');
const latencyBadge = $('#latency-badge');

let suggestions = [];
let activeIndex = -1;
let debounceTimer = null;
let lastReqId = 0;          // guards against out-of-order responses
const DEBOUNCE_MS = 120;

function currentMode() {
  return document.querySelector('input[name="mode"]:checked').value;
}

// ---- Suggestions ----------------------------------------------------------

function onInput() {
  clearTimeout(debounceTimer);
  const q = input.value;
  if (!q.trim()) {
    closeList();
    return;
  }
  hint.innerHTML = '<span class="spinner"></span> searching…';
  debounceTimer = setTimeout(() => fetchSuggestions(q), DEBOUNCE_MS);
}

async function fetchSuggestions(q) {
  const reqId = ++lastReqId;
  try {
    const res = await fetch(`/suggest?q=${encodeURIComponent(q)}&mode=${currentMode()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (reqId !== lastReqId) return; // a newer request already fired; drop this
    suggestions = data.suggestions || [];
    renderSuggestions(q);
    const badge = data.source ? `<span class="badge ${data.source}">${data.source}</span>` : '';
    latencyBadge.innerHTML = `${badge} ${data.node || ''} · ${data.tookMs ?? '?'} ms`;
    hint.textContent = '↑ ↓ to navigate · Enter to search · Esc to close';
  } catch (err) {
    if (reqId !== lastReqId) return;
    renderError('Could not load suggestions');
  }
}

function highlight(text, prefix) {
  const p = prefix.trim().toLowerCase();
  if (text.toLowerCase().startsWith(p)) {
    return `<b>${escapeHtml(text.slice(0, p.length))}</b>${escapeHtml(text.slice(p.length))}`;
  }
  return escapeHtml(text);
}

function renderSuggestions(q) {
  activeIndex = -1;
  if (!suggestions.length) {
    list.innerHTML = '<li class="empty">No suggestions</li>';
    list.hidden = false;
    return;
  }
  list.innerHTML = suggestions
    .map(
      (s, i) =>
        `<li role="option" data-i="${i}">
           <span class="q">${highlight(s.query, q)}</span>
           <span class="c">${Number(s.count).toLocaleString()}</span>
         </li>`
    )
    .join('');
  list.hidden = false;

  list.querySelectorAll('li').forEach((li) => {
    li.addEventListener('mousedown', (e) => {
      e.preventDefault(); // keep focus in input
      submitSearch(suggestions[Number(li.dataset.i)].query);
    });
  });
}

function renderError(msg) {
  list.innerHTML = `<li class="empty">${escapeHtml(msg)}</li>`;
  list.hidden = false;
  hint.textContent = '';
}

function closeList() {
  list.hidden = true;
  list.innerHTML = '';
  activeIndex = -1;
  suggestions = [];
}

function setActive(i) {
  const items = list.querySelectorAll('li[role="option"]');
  if (!items.length) return;
  activeIndex = (i + items.length) % items.length;
  items.forEach((li, idx) => li.classList.toggle('active', idx === activeIndex));
  items[activeIndex].scrollIntoView({ block: 'nearest' });
  input.value = suggestions[activeIndex].query;
}

// ---- Keyboard -------------------------------------------------------------

function onKeyDown(e) {
  if (list.hidden) {
    if (e.key === 'Enter') submitSearch(input.value);
    return;
  }
  switch (e.key) {
    case 'ArrowDown': e.preventDefault(); setActive(activeIndex + 1); break;
    case 'ArrowUp':   e.preventDefault(); setActive(activeIndex - 1); break;
    case 'Enter':
      e.preventDefault();
      submitSearch(activeIndex >= 0 ? suggestions[activeIndex].query : input.value);
      break;
    case 'Escape':    closeList(); break;
    default: break;
  }
}

// ---- Search submission ----------------------------------------------------

async function submitSearch(query) {
  const q = (query || '').trim();
  if (!q) return;
  input.value = q;
  closeList();
  resultBox.hidden = false;
  resultBox.className = 'result';
  resultBox.innerHTML = '<div class="msg"><span class="spinner"></span> Searching…</div>';
  try {
    const res = await fetch('/search', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: q }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    resultBox.className = 'result';
    resultBox.innerHTML = `
      <div class="msg">Response: <b>${escapeHtml(data.message)}</b></div>
      <div class="meta">query: “${escapeHtml(data.query)}” · recorded (will be reflected in suggestions & trending after the next batch flush)</div>`;
    // Give the batch a moment to flush, then refresh trending.
    setTimeout(loadTrending, 600);
  } catch (err) {
    resultBox.className = 'result error';
    resultBox.innerHTML = `<div class="msg">Search failed: <b>${escapeHtml(err.message)}</b></div>`;
  }
}

// ---- Trending -------------------------------------------------------------

async function loadTrending() {
  try {
    const res = await fetch('/trending');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const items = data.trending || [];
    if (!items.length) {
      trendingList.innerHTML = '<li class="muted">No activity yet — submit some searches.</li>';
      return;
    }
    trendingList.innerHTML = items
      .map(
        (t, i) =>
          `<li data-q="${escapeHtml(t.query)}">
             <span class="rank">${i + 1}</span>
             <span class="tq">${escapeHtml(t.query)}</span>
             <span class="tc">${Number(t.count).toLocaleString()} all-time</span>
           </li>`
      )
      .join('');
    trendingList.querySelectorAll('li[data-q]').forEach((li) =>
      li.addEventListener('click', () => submitSearch(li.dataset.q))
    );
  } catch (err) {
    trendingList.innerHTML = '<li class="muted">Could not load trending.</li>';
  }
}

// ---- Utils ----------------------------------------------------------------

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

// ---- Wire up --------------------------------------------------------------

input.addEventListener('input', onInput);
input.addEventListener('keydown', onKeyDown);
input.addEventListener('focus', () => { if (input.value.trim()) onInput(); });
document.addEventListener('click', (e) => {
  if (!e.target.closest('.search-wrap')) closeList();
});
searchBtn.addEventListener('click', () => submitSearch(input.value));
refreshBtn.addEventListener('click', loadTrending);
document.querySelectorAll('input[name="mode"]').forEach((r) =>
  r.addEventListener('change', () => { if (input.value.trim()) fetchSuggestions(input.value); })
);

loadTrending();
setInterval(loadTrending, 5000); // keep trending fresh

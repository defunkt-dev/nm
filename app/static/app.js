// Code editor (Steps 4/7/8), hold builder and document viewer. Plain JS, no dependencies.
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

const CodeEditor = {
  rows: [], opts: null, timer: null, lastFindings: [],

  init(opts) {
    this.opts = opts;
    this.rows = (opts.codes || []).map(c => ({
      code: c.code, description: c.description, evidence: c.evidence || [], note: c.note || '',
      qa_comment: c.qa_comment || '', symptom_rating: c.symptom_rating, primary_ok: true,
    }));
    // attach the submit hook first, so a later rendering problem can never submit an empty list
    const form = document.getElementById('codes-form');
    form.addEventListener('submit', () => { document.getElementById('codes_json').value = JSON.stringify(this.payload()); });
    this.mount();
    this.render();
    this.check();
  },

  payload() {
    return this.rows.map(r => ({ code: r.code, note: r.note, qa_comment: r.qa_comment, symptom_rating: r.symptom_rating }));
  },

  // Skeleton (header, rows container, search box) is built once; render() only redraws the rows, so typing in the
  // search box is never interrupted by a background re-check.
  mount() {
    const el = document.getElementById('editor');
    el.innerHTML = `
      <div class="rounded-lg ring-1 ring-slate-200">
        <div class="grid grid-cols-[28px_70px_110px_1fr_28px] gap-2 px-3 py-2 bg-slate-50 text-[11px] uppercase font-semibold text-slate-500">
          <span></span><span>#</span><span>Code</span><span>Description · evidence</span><span></span></div>
        <div id="rows"></div>
        <div class="border-t border-slate-200 p-3 bg-white">
          <input id="code-search" class="input" placeholder="Add a code — search by code (I50) or words (heart failure)" autocomplete="off">
          <div id="search-results" class="mt-2 hidden max-h-72 overflow-auto rounded-lg bg-white shadow-sm ring-1 ring-slate-200"></div>
        </div>
      </div>`;
    const rowsEl = document.getElementById('rows');
    this.bindDrag(rowsEl);
    // event delegation: survives row re-renders
    rowsEl.addEventListener('click', e => {
      const b = e.target.closest('[data-remove]');
      if (b) { this.rows.splice(+b.dataset.remove, 1); this.render(); this.check(); }
    });
    rowsEl.addEventListener('input', e => {
      const n = e.target.closest('[data-note]');
      if (n) this.rows[+n.dataset.note][this.opts.mode === 'qa' ? 'qa_comment' : 'note'] = n.value;
    });
    rowsEl.addEventListener('change', e => {
      const c = e.target.closest('[data-code]');
      if (c) { this.rows[+c.dataset.code].code = c.value.trim().toUpperCase(); this.check(true); }
    });
    this.bindSearch();
  },

  // Drag to reorder by the ⠿ handle (pointer events; works for mouse, touch and pen).
  bindDrag(rowsEl) {
    let from = -1, to = -1, marker = null;
    const rowEls = () => [...rowsEl.querySelectorAll('.code-row')];
    const indexAt = y => {
      const els = rowEls();
      for (let i = 0; i < els.length; i++) {
        const r = els[i].getBoundingClientRect();
        if (y < r.top + r.height / 2) return i;
      }
      return els.length;
    };
    const place = y => {
      to = indexAt(y);
      const els = rowEls();
      const ref = els[to];
      const r = (ref || els[els.length - 1]).getBoundingClientRect(), box = rowsEl.getBoundingClientRect();
      marker.style.top = ((ref ? r.top : r.bottom) - box.top - 1) + 'px';
    };
    const move = e => { e.preventDefault(); place(e.clientY); };
    const up = () => {
      document.removeEventListener('pointermove', move);
      document.removeEventListener('pointerup', up);
      marker.remove(); marker = null;
      rowEls()[from]?.classList.remove('opacity-40');
      const target = to > from ? to - 1 : to;
      if (from >= 0 && target >= 0 && target !== from) {
        const [m] = this.rows.splice(from, 1); this.rows.splice(target, 0, m); this.render(); this.check();
      }
      from = to = -1;
    };
    rowsEl.addEventListener('pointerdown', e => {
      const handle = e.target.closest('.drag');
      if (!handle || e.button !== 0) return;
      e.preventDefault();
      from = rowEls().indexOf(handle.closest('.code-row'));
      if (from < 0) return;
      rowEls()[from].classList.add('opacity-40');
      rowsEl.style.position = 'relative';
      marker = document.createElement('div');
      marker.className = 'absolute left-0 right-0 h-0.5 bg-indigo-500 pointer-events-none z-10';
      rowsEl.appendChild(marker);
      place(e.clientY);
      document.addEventListener('pointermove', move);
      document.addEventListener('pointerup', up);
    });
  },

  render() {
    const qa = this.opts.mode === 'qa';
    document.getElementById('rows').innerHTML = this.rows.map((r, i) => this.rowHtml(r, i, qa)).join('') ||
      '<div class="px-3 py-4 text-sm text-slate-500">No codes yet — search below to add a primary diagnosis.</div>';
  },

  rowHtml(r, i, qa) {
    const ev = (r.evidence || []).map(e => `<div class="text-xs text-slate-500"><span class="uppercase text-[10px] font-semibold text-slate-400">${esc(e.source)}</span> “${esc(e.quote)}”${e.document ? ` <span class="text-slate-400">— ${esc(e.document)}</span>` : ''}</div>`).join('');
    const bad = this.lastFindings.some(f => f.level === 'block' && f.code === r.code);
    return `<div class="code-row grid grid-cols-[28px_70px_110px_1fr_28px] gap-2 px-3 py-2.5 border-t border-slate-100 items-start ${i === 0 ? 'bg-indigo-50/40' : 'bg-white'}">
      <span class="drag select-none text-lg leading-6" title="Drag to reorder">⠿</span>
      <span class="text-xs font-semibold pt-1.5 ${i === 0 ? 'text-indigo-700' : 'text-slate-400'}">${i === 0 ? 'PRIMARY' : i + 1}</span>
      <input data-code="${i}" value="${esc(r.code)}" class="input !py-1 font-mono ${bad ? '!border-rose-400 !bg-rose-50' : ''}">
      <div><div class="text-sm">${r.description ? esc(r.description) : '<span class="text-rose-700">Not a valid billable code</span>'}</div>${ev}
        <input data-note="${i}" value="${esc(qa ? r.qa_comment : r.note)}" placeholder="${qa ? 'QA comment for the coder (optional)' : 'Coder note (optional)'}" class="mt-1 w-full text-xs border-0 border-b border-dashed border-slate-200 focus:outline-none focus:border-indigo-400 bg-transparent py-0.5"></div>
      <button type="button" data-remove="${i}" class="text-slate-400 hover:text-rose-600 pt-1" title="Remove">✕</button>
    </div>`;
  },

  bindSearch() {
    const input = document.getElementById('code-search'), box = document.getElementById('search-results');
    let t = null;
    input.oninput = () => {
      clearTimeout(t);
      const q = input.value.trim();
      if (!q) { box.classList.add('hidden'); return; }
      t = setTimeout(() => fetch(`/api/codes?q=${encodeURIComponent(q)}`).then(r => r.json()).then(list => {
        const asPrimary = this.rows.length === 0;
        box.innerHTML = list.length ? list.map(c => {
          const disabled = asPrimary && !c.primary_ok;
          return `<button type="button" ${disabled ? 'disabled' : ''} data-pick="${esc(c.code)}" data-desc="${esc(c.description)}"
            class="w-full text-left px-3 py-2 text-sm border-b border-slate-50 ${disabled ? 'opacity-40 cursor-not-allowed' : 'hover:bg-indigo-50'}">
            <span class="font-mono font-medium">${esc(c.code)}</span> ${esc(c.description)}
            ${c.primary_ok ? `<span class="text-[11px] text-slate-400"> · ${esc(c.group)}</span>` : '<span class="text-[11px] text-amber-700"> · not allowed as primary</span>'}</button>`;
        }).join('') : '<div class="px-3 py-2 text-sm text-slate-500">No matching billable codes.</div>';
        box.classList.remove('hidden');
        box.querySelectorAll('[data-pick]').forEach(b => b.onclick = () => {
          if (this.rows.some(r => r.code === b.dataset.pick)) { input.value = ''; box.classList.add('hidden'); return; }
          this.rows.push({ code: b.dataset.pick, description: b.dataset.desc, evidence: [], note: '', qa_comment: '' });
          input.value = ''; box.classList.add('hidden');
          this.render(); this.check();
        });
      }), 200);
    };
  },

  makePrimary(code) {
    const i = this.rows.findIndex(r => r.code === code);
    if (i > 0) { const [m] = this.rows.splice(i, 1); this.rows.unshift(m); this.render(); this.check(); }
  },
  replace(code, withCode) {
    const r = this.rows.find(r => r.code === code);
    if (r) { r.code = withCode; r.description = ''; this.check(true); }
  },

  check(rerender) {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      fetch(`/visits/${this.opts.visitId}/codes/check`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ codes: this.rows.map(r => r.code) }) })
        .then(r => r.json()).then(d => {
          d.codes.forEach((c, i) => { if (this.rows[i]) { this.rows[i].code = c.code; this.rows[i].description = c.description; } });
          this.lastFindings = d.findings;
          this.render();
          this.renderFindings(d.findings);
          if (this.opts.mode === 'qa') this.renderScore();
        });
    }, rerender ? 0 : 150);
  },

  renderFindings(fs) {
    const el = document.getElementById('findings');
    const blocks = fs.filter(f => f.level === 'block'), warns = fs.filter(f => f.level === 'warn');
    const btn = (f) => (f.fixes || []).map(x => x.action === 'make_primary'
      ? `<button type="button" class="ml-2 chip bg-white ring-1 ring-indigo-300 text-indigo-700 hover:bg-indigo-50" onclick="CodeEditor.makePrimary('${esc(x.code)}')">Make ${esc(x.code)} primary</button>`
      : `<button type="button" class="ml-2 chip bg-white ring-1 ring-indigo-300 text-indigo-700 hover:bg-indigo-50" onclick="CodeEditor.replace('${esc(x.code)}','${esc(x.with)}')">Use ${esc(x.with)}</button>`).join('');
    el.innerHTML = blocks.map(f => `<div class="mb-2 rounded-lg bg-rose-50 ring-1 ring-rose-200 px-3 py-2 text-sm text-rose-800">⛔ ${esc(f.message)}${btn(f)}</div>`).join('') +
                   warns.map(f => `<div class="mb-2 rounded-lg bg-amber-50 ring-1 ring-amber-200 px-3 py-2 text-sm text-amber-900">⚠️ ${esc(f.message)}${btn(f)}</div>`).join('');
    const ab = document.getElementById('approve-btn'), why = document.getElementById('approve-why');
    if (ab) { ab.disabled = blocks.length > 0; why.textContent = blocks.length ? 'Fix the red items to continue.' : ''; }
  },

  renderScore() {
    const c = this.opts.coderCodes || [], q = this.rows.map(r => r.code);
    const un = x => (x || '').replace('.', '');
    const primary = (c[0] && q[0] && un(c[0]) === un(q[0])) ? 0 : 1;
    const ex = new Set([un(c[0]), un(q[0])]);
    const cs = new Set(c.map(un).filter(x => !ex.has(x))), qs = new Set(q.map(un).filter(x => !ex.has(x)));
    const a = [...cs].filter(x => !qs.has(x)).length, b = [...qs].filter(x => !cs.has(x)).length;
    const sec = Math.max(a, b), score = Math.max(0, 100 - 10 * primary - 2 * sec);
    document.getElementById('qa-score').innerHTML =
      `Projected score <span class="chip ${score >= 98 ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'}">${score}</span>
       <span class="text-slate-500">· ${primary} primary, ${sec} secondary error(s) vs the coder's list (−10 / −2 each)</span>`;
  },
};

const Hold = {
  items: [],
  open() { document.getElementById('hold-builder').classList.remove('hidden'); if (!this.items.length) this.add(); else this.render();
           document.getElementById('hold-builder').scrollIntoView({ behavior: 'smooth' }); },
  close() { document.getElementById('hold-builder').classList.add('hidden'); },
  add(reason = '', note = '', code_ref = '') { this.items.push({ reason, note, code_ref }); this.render(); },
  addConfirmation(condition, quote) {
    this.open();
    const empty = this.items.findIndex(i => !i.reason && !i.note);
    const item = { reason: 'PHYSICIAN_CONFIRMATION', code_ref: condition,
      note: `The nurse notes mention ${condition}${quote ? ` (“${quote}”)` : ''}, but the physician documentation does not. Please obtain physician confirmation of whether this is an active diagnosis.` };
    if (empty >= 0) this.items[empty] = item; else this.items.push(item);
    this.render();
  },
  render() {
    const el = document.getElementById('hold-items');
    el.innerHTML = this.items.map((it, i) => `
      <div class="rounded-lg ring-1 ring-slate-200 p-3 space-y-2">
        <div class="flex gap-2">
          <select data-r="${i}" class="input !w-72"><option value="">Choose a reason…</option>
            ${window.HOLD_REASONS.map(([k, l]) => `<option value="${k}" ${k === it.reason ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>
          <input data-c="${i}" class="input" placeholder="Related diagnosis / code (optional)" value="${esc(it.code_ref)}">
          <button type="button" data-x="${i}" class="text-slate-400 hover:text-rose-600 px-2">✕</button>
        </div>
        <textarea data-n="${i}" class="input" rows="2" placeholder="Exactly what the agency needs to send or clarify">${esc(it.note)}</textarea>
      </div>`).join('');
    el.querySelectorAll('[data-r]').forEach(s => s.onchange = () => { this.items[+s.dataset.r].reason = s.value; this.valid(); });
    el.querySelectorAll('[data-n]').forEach(s => s.oninput = () => { this.items[+s.dataset.n].note = s.value; this.valid(); });
    el.querySelectorAll('[data-c]').forEach(s => s.oninput = () => { this.items[+s.dataset.c].code_ref = s.value; });
    el.querySelectorAll('[data-x]').forEach(b => b.onclick = () => { this.items.splice(+b.dataset.x, 1); this.render(); });
    this.valid();
    document.getElementById('hold-form').onsubmit = () => {
      document.getElementById('items_json').value = JSON.stringify(this.items);
      if (window.CodeEditor && CodeEditor.opts) document.getElementById('hold_codes_json').value = JSON.stringify(CodeEditor.payload());
    };
  },
  valid() {
    const ok = this.items.length > 0 && this.items.every(i => i.reason && i.note.trim());
    document.getElementById('hold-send').disabled = !ok;
  },
};
window.CodeEditor = CodeEditor; window.Hold = Hold;

const DocView = {
  open(id, title) {
    document.getElementById('docview-title').textContent = title || 'Document';
    document.getElementById('docview-tab').href = `/documents/${id}`;
    document.getElementById('docview-frame').src = `/documents/${id}`;
    document.getElementById('docview').classList.remove('hidden');
    document.body.style.overflow = 'hidden';
  },
  close() {
    document.getElementById('docview').classList.add('hidden');
    document.getElementById('docview-frame').src = 'about:blank';
    document.body.style.overflow = '';
  },
};
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !document.getElementById('docview')?.classList.contains('hidden')) DocView.close(); });
window.DocView = DocView;

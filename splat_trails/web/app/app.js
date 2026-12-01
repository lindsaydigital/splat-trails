// Splat Trails app: talks to the local server's JSON API (see splat_trails/server.py).
const $ = id => document.getElementById(id);
const api = async (path, opts = {}) => {
  const r = await fetch('/api/' + path, { headers: { 'content-type': 'application/json' }, ...opts });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
};
const post = (path, body) => api(path, { method: 'POST', body: JSON.stringify(body || {}) });
const fmtTime = s => { s = Math.max(0, s); const m = Math.floor(s / 60); return `${m}:${(s - m * 60).toFixed(1).padStart(4, '0')}` };
const fmtDur = s => s == null ? '' : s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms) } };

let status = null, cur = null, desc = null, poll = null, afterLicense = null;

// ---- health + project list ---------------------------------------------------------------------------------------
async function loadStatus() {
  status = await api('status');
  const req = status.requirements, todo = req.filter(r => !r.ok && !r.optional);
  $('reqbtn').innerHTML = `<span class="chip ${todo.length ? (todo.some(r => r.id !== 'license') ? 'bad' : 'warn') : 'ok'}">${todo.length ? `${todo.length} to do` : 'Ready'}</span> Requirements`;
  $('reqlist').innerHTML = req.map(r => `<li class="${r.ok ? 'ok' : r.optional ? 'later' : r.id === 'license' ? 'warn' : 'bad'}">
    <i aria-hidden="true"></i>
    <div><a href="${r.link}" target="_blank" rel="noopener">${r.name} ↗</a>${r.note ? `<p>${r.note}</p>` : ''}
      ${!r.ok && r.how ? `<code>${r.how}</code>` : ''}</div>
    <span class="state">${r.id === 'license' && !r.ok ? '<button type="button" class="primary small" id="reqsign">Review and accept</button>' : r.state}</span></li>`).join('');
  const sign = $('reqsign'); if (sign) sign.onclick = () => { afterLicense = null; $('license').showModal() };
  $('workspace').textContent = `Projects are saved in ${status.workspace}`;
  $('liclink').href = status.license_url;
}
async function loadProjects() {
  const list = await api('projects');
  $('projlist').innerHTML = list.map(p => `<li><button data-p="${p.name}" ${p.name === cur ? 'aria-current="true"' : ''}><b>${p.name}</b>
    <span>${p.video ? p.video : 'no video yet'}${p.frames ? ` · ${p.frames} frames` : ''}${p.built ? ' · built' : ''}</span></button></li>`).join('');
  for (const b of $('projlist').querySelectorAll('button')) b.onclick = () => select(b.dataset.p);
}
$('newproj').onsubmit = async e => {
  e.preventDefault();
  try { const d = await post('projects', { name: $('newname').value }); $('newname').value = ''; await select(d.project.name) } catch (err) { alert(err.message) }
};

// ---- one project -------------------------------------------------------------------------------------------------
async function select(name) {
  cur = name; location.hash = encodeURIComponent(name);
  $('welcome').hidden = true; $('project').hidden = false;
  desc = await api(`projects/${encodeURIComponent(name)}`);
  render(true); loadProjects();
  if (desc.status.running) startPolling();
}
const P = () => `projects/${encodeURIComponent(cur)}`;

function render(full) {
  const d = desc, pr = d.project, s = pr.settings, info = pr.probe;
  $('pname').textContent = pr.name;
  const running = d.status.running;
  $('pstate').className = 'chip ' + (running ? 'warn' : d.built && !d.stale.length ? 'ok' : '');
  $('pstate').textContent = running ? 'Building…' : d.built && !d.stale.length ? 'Built' : d.built ? 'Settings changed' : info ? 'Ready to build' : 'Needs a video';

  // video
  $('vinfo').hidden = !info;
  $('drop').classList.toggle('has-video', !!info);
  $('droptitle').textContent = info ? 'Replace the video' : 'Drop a video here';
  $('dropsub').textContent = info ? `(now: ${pr.video_name || pr.video.split('/').pop()})` : 'or click to choose';
  if (info && full) {
    $('meta').innerHTML = [['Length', fmtTime(info.duration)], ['Size', `${info.width} × ${info.height}`], ['Frame rate', `${info.fps.toFixed(2)} fps`],
      ['Codec', info.codec], ['Lens', info.lens_label || (info.lens_mm ? info.lens_mm + ' mm' : 'not in metadata')]]
      .map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('');
    const n = 8; $('strip').innerHTML = Array.from({ length: n }, (_, i) => `<img loading="lazy" data-t="${(i + 0.5) / n * info.duration}" src="/api/${P()}/thumb?w=240&t=${((i + 0.5) / n * info.duration).toFixed(2)}" alt="">`).join('');
    for (const k of ['r-start', 'r-end']) { $(k).max = info.duration.toFixed(2) }
    $('r-start').value = s.start; $('r-end').value = s.end || info.duration;
    updateRange(true);
  }
  // settings
  for (const el of document.querySelectorAll('[data-k]')) {
    const v = s[el.dataset.k];
    if (el.type === 'checkbox') el.checked = !!v; else if (document.activeElement !== el) el.value = v;
  }
  for (const b of $('step').querySelectorAll('button')) b.setAttribute('aria-checked', String(+b.dataset.v === s.step));
  for (const o of document.querySelectorAll('[data-o]')) o.textContent = fmtSetting(o.dataset.o, s[o.dataset.o]);
  for (const h of document.querySelectorAll('[data-h]')) h.textContent = d.help[h.dataset.h] || '';
  const hfov = 2 * Math.atan(s.width / 2 / d.f_px) * 180 / Math.PI;
  $('fovline').textContent = `${d.f_px} px focal length at ${s.width} px wide: a ${hfov.toFixed(0)}° horizontal view.`;
  const e = d.estimate, st = pr.stats;
  $('estimate').innerHTML = [
    [e.frames, 'frames through SHARP'], [`~${fmtDur(e.sharp_minutes * 60)}`, 'SHARP time (once)'], [`${e.raw_gb} GB`, 'raw SHARP output on disk'],
    [st ? st.splats_per_frame.toLocaleString() : `~${e.splats_per_frame.toLocaleString()}`, st ? 'splats per frame (built)' : `splats per frame (${e.people_share_measured ? 'measured matte' : 'guess'})`],
    [st ? `${st.export_mb} MB` : `~${e.export_mb} MB`, st ? 'to download (built)' : 'to download (estimate)']]
    .map(([v, l]) => `<div><b>${v}</b><span>${l}</span></div>`).join('');
  // build
  renderStages();
  // result
  const built = d.built && !running;
  $('viewerwrap').hidden = $('resultbtns').hidden = $('hosthint').hidden = !built;
  $('resultnote').hidden = built;
  if (built) {
    const src = `/projects/${encodeURIComponent(cur)}/export/index.html?edit=1`;
    if (full || $('viewer').dataset.src !== src + pr.stats?.export_mb) { $('viewer').src = src; $('viewer').dataset.src = src + pr.stats?.export_mb }
    $('openfull').href = `/projects/${encodeURIComponent(cur)}/export/index.html?edit=1`;
    $('zip').href = `/api/${P()}/export.zip`;
    $('exportpath').textContent = `Static site in ${status.workspace}/${pr.name}/export`;
  }
}
const fmtSetting = (k, v) => k === 'min_area' ? `${(v * 100).toFixed(3)}% of frame` : k === 'sky' ? (v ? v : 'off') : k === 'splat_size' ? `${(+v).toFixed(2)}×` : v;

function renderStages() {
  const d = desc, st = d.status, stale = new Set(d.stale);
  const times = { ...(d.project.times || {}), ...(st.times || {}) };
  $('stages').innerHTML = d.stages.map((x, i) => {
    const run = st.running && st.stage === x.id, pending = st.running && st.stages?.includes(x.id) && !run && stale.has(x.id);
    const done = !stale.has(x.id) && !run;
    const cls = run ? 'run' : done ? 'done' : pending ? 'queued' : '';
    const pct = run ? (st.total ? 100 * st.done / st.total : null) : done ? 100 : 0;
    const note = run ? (st.total ? `${st.sub ? st.sub + ' · ' : ''}${st.done} / ${st.total}${st.unit ? ' ' + st.unit : ''}${st.eta ? ` · ${fmtDur(st.eta)} left` : ''}` : (st.sub || 'working…'))
      : done ? (times[x.id] != null ? `done in ${fmtDur(times[x.id])}` : 'done') : pending ? 'queued' : 'to do';
    const bar = pct === null ? '<div class="sbar busy"><i></i></div>' : `<div class="sbar"><i style="width:${pct}%"></i></div>`;
    return `<li class="${cls}"><span class="sn">${i + 1}</span><b>${x.label}</b>${bar}<span class="note">${note}</span></li>`;
  }).join('');
  $('pbar').hidden = true;
  $('log').textContent = (st.log || []).join('\n');
  $('stop').hidden = !st.running;
  $('build').disabled = st.running || !d.project.probe || !status.sharp_installed || !status.ffmpeg;
  const first = d.stale[0];
  $('build').textContent = st.running ? 'Building…' : !first ? 'Up to date' : first === 'export' ? 'Update the splats' : first === 'matte' ? 'Rebuild from the matte' : 'Build';
  if (!st.running && !first) $('build').disabled = true;
  $('buildnote').textContent = st.error ? `Stopped with an error: ${st.error}` : st.running ? '' :
    !first ? '' : ['extract', 'sharp', 'plate'].includes(first) ? `SHARP runs on every frame: about ${fmtDur(d.estimate.sharp_minutes * 60)}. You can stop and resume.` : 'Takes seconds to a minute; SHARP is not rerun.';
}

// ---- settings ----------------------------------------------------------------------------------------------------
const saveSettings = debounce(async changes => { desc = await post(`${P()}/settings`, changes); render(false) }, 250);
for (const el of document.querySelectorAll('[data-k]')) {
  el.addEventListener('input', () => {
    const k = el.dataset.k, v = el.type === 'checkbox' ? el.checked : el.tagName === 'SELECT' ? el.value : +el.value;
    const o = document.querySelector(`[data-o="${k}"]`); if (o) o.textContent = fmtSetting(k, v);
    saveSettings({ [k]: v });
    if (['threshold', 'min_area', 'sky'].includes(k) && !$('previmg').hidden) loadPreview();
  });
}
for (const b of $('step').querySelectorAll('button')) b.onclick = () => saveSettings({ step: +b.dataset.v });

// in / out points
const thumbAt = debounce((img, t) => { img.src = `/api/${P()}/thumb?w=480&t=${t.toFixed(2)}` }, 120);
function updateRange(initial) {
  let a = +$('r-start').value, b = +$('r-end').value;
  if (b - a < 0.5) { if (document.activeElement === $('r-start')) a = b - 0.5; else b = a + 0.5; $('r-start').value = a; $('r-end').value = b }
  $('tin').textContent = fmtTime(a); $('tout').textContent = fmtTime(b);
  for (const img of $('strip').children) img.classList.toggle('in', +img.dataset.t >= a && +img.dataset.t <= b);
  if (initial) { $('thin').src = `/api/${P()}/thumb?w=480&t=${a.toFixed(2)}`; $('thout').src = `/api/${P()}/thumb?w=480&t=${Math.max(0, b - 0.05).toFixed(2)}` }
  else { thumbAt($('thin'), a); thumbAt($('thout'), Math.max(0, b - 0.05)) }
}
for (const k of ['r-start', 'r-end']) $(k).addEventListener('input', () => { updateRange(false); saveSettings({ start: +$('r-start').value, end: +$('r-end').value }) });

// ---- video in ----------------------------------------------------------------------------------------------------
function upload(file) {
  const xhr = new XMLHttpRequest();
  xhr.open('PUT', `/api/${P()}/video?filename=${encodeURIComponent(file.name)}`);
  $('upbar').hidden = false;
  xhr.upload.onprogress = e => { $('upbar').firstElementChild.style.width = `${100 * e.loaded / e.total}%` };
  xhr.onload = () => { $('upbar').hidden = true; if (xhr.status === 200) { desc = JSON.parse(xhr.responseText); render(true); loadProjects() } else alert(JSON.parse(xhr.responseText).error) };
  xhr.send(file);
}
$('file').onchange = () => $('file').files[0] && upload($('file').files[0]);
for (const ev of ['dragenter', 'dragover']) $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.add('over') });
for (const ev of ['dragleave', 'drop']) $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.remove('over') });
$('drop').addEventListener('drop', e => e.dataTransfer.files[0] && upload(e.dataTransfer.files[0]));
$('drop').addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click() } });
$('pathform').onsubmit = async e => {
  e.preventDefault();
  try { desc = await post(`${P()}/video-path`, { path: $('vpath').value }); render(true); loadProjects() } catch (err) { alert(err.message) }
};

// ---- matte preview -----------------------------------------------------------------------------------------------
async function loadPreview() {
  const s = desc.project.settings;
  $('previmg').hidden = false;
  $('previmg').src = `/api/${P()}/matte-preview?i=${$('prevpos').value}&threshold=${s.threshold}&min_area=${s.min_area}&sky=${s.sky}&_=${Date.now()}`;
}
$('prevbtn').onclick = async () => {
  if (desc.stale.includes('extract')) {
    $('prevbtn').textContent = 'Extracting frames…'; $('prevbtn').disabled = true;
    try { await post(`${P()}/build`, { stages: ['extract'] }); await waitForRunner(); } catch (err) { alert(err.message) }
    $('prevbtn').textContent = 'Preview the people matte'; $('prevbtn').disabled = false;
    desc = await api(P()); render(false);
  }
  loadPreview();
};
$('prevpos').addEventListener('input', debounce(loadPreview, 150));
async function waitForRunner() { for (;;) { await new Promise(r => setTimeout(r, 700)); const d = await api(P()); if (!d.status.running) return d } }

// ---- build -------------------------------------------------------------------------------------------------------
async function build() {
  try { desc = await post(`${P()}/build`); render(false); startPolling() } catch (err) { alert(err.message) }
}
$('build').onclick = () => { if (status.license_accepted) return build(); afterLicense = build; $('license').showModal() };
$('licok').onchange = () => $('licyes').disabled = !$('licok').checked;
$('licno').onclick = () => $('license').close();
$('licyes').onclick = async () => { await post('license/accept'); $('license').close(); await loadStatus(); afterLicense?.(); afterLicense = null };
$('reqbtn').onclick = e => { e.stopPropagation(); const open = $('reqpanel').hidden; $('reqpanel').hidden = !open; $('reqbtn').setAttribute('aria-expanded', open) };
$('reqrefresh').onclick = () => loadStatus();
document.addEventListener('click', e => { if (!$('reqpanel').hidden && !e.target.closest('.reqwrap') && !e.target.closest('dialog')) { $('reqpanel').hidden = true; $('reqbtn').setAttribute('aria-expanded', false) } });
$('stop').onclick = () => post('stop');
function startPolling() {
  clearInterval(poll);
  poll = setInterval(async () => {
    const was = desc.status.running;
    desc = await api(P());
    if (desc.status.running) renderStages();
    else { clearInterval(poll); render(was); loadProjects() }
  }, 1000);
}

// ---- start -------------------------------------------------------------------------------------------------------
await loadStatus();
await loadProjects();
if (location.hash.length > 1) select(decodeURIComponent(location.hash.slice(1))).catch(() => {});

const $ = selector => document.querySelector(selector);
const names = { classification: '地物分类', detection: '目标检测', change_detection: '变化检测', preprocessing: '数据预处理', time_series: '时序分析', classification_map: '地物分类图' };
Object.assign(names, {document_list: '文档列表', document_read: '读取文档', document_create: '创建文档', document_edit: '编辑文档'});
const prompts = { classification: '对秋季光学影像做地物分类', detection: '对秋季光学影像做目标检测', change_detection: '对春季和秋季影像做变化检测', preprocessing: '对选择的多源影像进行数据预处理', time_series: '对全部光学影像做 NDVI 时序分析' };
const state = { session: null, selected: new Set(), datasets: [], busy: false, sending: false, generation: 0, runs: new Map(), artifacts: new Map() };
let modelOptions = null;
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error?.message ?? `HTTP ${response.status}`);
  return body;
}
function error(message) { $('#form-error').hidden = !message; $('#form-error').textContent = message; }
function updateComposer() {
  $('#send-button').disabled = state.busy || state.sending || state.switchingModels || !$('#prompt').value.trim();
  $('#new-session').disabled = state.sending;
  $('#send-button').textContent = state.busy || state.sending ? '⋯' : '↑';
  $('#char-count').textContent = `${$('#prompt').value.length} / 2000`;
}
function fillPrompt(text) { $('#prompt').value = text; $('#prompt').focus(); updateComposer(); }
$('#prompt').addEventListener('input', updateComposer);
$('#prompt').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!$('#send-button').disabled) $('#chat-form').requestSubmit(); }
});
function setPanel(id) {
  document.querySelectorAll('.inspector-panel').forEach(el => { el.hidden = el.id !== id; });
  document.querySelectorAll('[data-panel]').forEach(el => el.setAttribute('aria-selected', String(el.dataset.panel === id)));
}
document.querySelector('.inspector-tabs').addEventListener('click', event => { const button = event.target.closest('[data-panel]'); if (button) setPanel(button.dataset.panel); });
function openInspector() { document.body.classList.remove('inspector-closed'); document.body.classList.add('inspector-open'); $('#toggle-inspector').setAttribute('aria-expanded', 'true'); }
$('#attach-data').addEventListener('click', () => { setPanel('data-panel'); openInspector(); });
$('#toggle-inspector').addEventListener('click', () => {
  const visible = getComputedStyle($('#inspector')).display !== 'none';
  document.body.classList.toggle('inspector-closed', visible);
  document.body.classList.toggle('inspector-open', !visible);
  $('#toggle-inspector').setAttribute('aria-expanded', String(!visible));
});
function renderDatasets() {
  const filter = $('#modality-filter').value;
  $('#datasets').innerHTML = state.datasets.filter(d => !filter || d.modality === filter).map(d => `<label class="dataset-item"><span class="dataset-icon ${d.modality === 'sar' ? 'sar' : ''}">▧</span><span class="dataset-description"><strong>${escape(d.crs === 'LOCAL:PATCH' ? d.title : d.source + ' · ' + d.acquiredAt.slice(0, 10))}</strong><code>${escape(d.id)}</code><small>${d.crs === 'LOCAL:PATCH' ? 'HSI + LiDAR · 11×11 配对 patch' : (d.modality === 'sar' ? 'SAR' : '多光谱') + ' · ' + escape(d.resolution) + ' m'} · ${(d.sizeBytes / 1024 ** 3).toFixed(1)} GB · ${d.synthetic ? '模拟' : '真实'}</small></span><input type="checkbox" data-dataset="${escape(d.id)}" aria-label="选择 ${escape(d.id)}" ${state.selected.has(d.id) ? 'checked' : ''}></label>`).join('');
  $('#attached-datasets').innerHTML = [...state.selected].map(id => `<span class="attachment-chip">▧ ${escape(id)} <button data-remove="${escape(id)}" aria-label="取消选择 ${escape(id)}">×</button></span>`).join('');
  $('#selected-count').textContent = state.selected.size ? `已选择 ${state.selected.size} 景（含隐藏项）` : '未指定数据 · 自动选择';
}
$('#datasets').addEventListener('change', event => { const id = event.target.dataset.dataset; if (!id) return; event.target.checked ? state.selected.add(id) : state.selected.delete(id); renderDatasets(); });
$('#modality-filter').addEventListener('change', renderDatasets);
$('#clear-selection').addEventListener('click', () => { state.selected.clear(); renderDatasets(); });
$('#attached-datasets').addEventListener('click', event => { const button = event.target.closest('[data-remove]'); if (button) { state.selected.delete(button.dataset.remove); renderDatasets(); } });

function preview(artifact) {
  if (!artifact) return '';
  const p = artifact.payload;
  if (artifact.operation.startsWith('document_')) {
    const url = `/api/artifacts/${encodeURIComponent(artifact.id)}/document`;
    return `<div class="result-preview"><p>文档：${escape(p.path || '文档工作区')}</p>${p.content ? `<pre style="white-space:pre-wrap">${escape(p.content.slice(0,1800))}</pre>` : ''}${p.snapshotId ? `<a class="artifact-link" href="${url}">下载文档版本 ↗</a>` : ''}${Array.isArray(p.files) ? p.files.map(f => `<p>${escape(f.path)} · ${escape(f.sizeBytes)} bytes</p>`).join('') : ''}</div>`;
  }
  if (artifact.operation === 'classification_map' && p.imageId) {
    const url = `/api/artifacts/${encodeURIComponent(artifact.id)}/image.png`;
    return `<figure class="classification-map"><a href="${url}" target="_blank" rel="noopener"><img src="${url}" alt="Houston 地物分类图，含15类图例；深色为未预测区域" loading="lazy"></a><figcaption>地物分类图 · ${escape(p.mappedPixelCount)} 个测试像素 · 深色为 NoData · 点击查看大图</figcaption><a class="artifact-link" href="${url}" download="houston-classification.png">下载 PNG 分类图 ↗</a></figure>`;
  }
  const labels = { water: '水体', vegetation: '植被', built_up: '建设用地', bare_soil: '裸地' };
  let values = [];
  if (Array.isArray(p.classes)) values = p.classes.map(c => ({ label: labels[c.label] ?? c.label, value: c.fraction, text: `${(c.fraction * 100).toFixed(0)}%` }));
  if (Array.isArray(p.points)) values = p.points.map(c => ({ label: c.date, value: c.value, text: c.value.toFixed(2) }));
  if (Number.isFinite(p.changedFraction)) values = [{ label: '地物变化占比', value: p.changedFraction, text: `${(p.changedFraction * 100).toFixed(1)}%` }];
  return values.length ? `<div class="result-preview"><p class="result-label">${artifact.provenance.synthetic ? '合成数据 · 示例统计' : '工具返回统计'}</p>${values.map(v => `<div class="result-row"><span>${escape(v.label)}</span><span>${escape(v.text)}</span></div><meter min="0" max="1" value="${Number.isFinite(v.value) ? Math.max(0, Math.min(1, v.value)) : 0}" aria-label="${escape(v.label)} ${escape(v.text)}"></meter>`).join('')}</div>` : '';
}
function validationDetails(run) {
  const checked = run.steps.filter(s => s.validation || s.attempts?.length);
  if (!checked.length) return '';
  const labels = { passed: '校验通过', failed: '校验失败', skipped: '校验跳过' };
  const reasons = { global_disabled: '总开关关闭', validator_disabled: '单项开关关闭', not_configured: '未配置专用验证器' };
  return `<details><summary>模型结果校验 · ${checked.length} 项</summary>${checked.map(s => {
    const v = s.validation ?? {};
    const attempts = s.attempts ?? v.attempts ?? [];
    return `<p>${escape(s.title ?? names[s.operation])}：${escape(v.circuitState === 'open' ? '连续 3 次失败，已熔断' : labels[v.status] ?? '执行中')}${v.reason ? `（${escape(reasons[v.reason] ?? v.reason)}）` : ''}</p>${attempts.map(a => `<p>第 ${escape(a.attempt)}/3 次：${escape(({running: '执行中', succeeded: '完成', failed: '失败', cancelled: '取消或超时'})[a.status] ?? a.status)}${a.validation?.errors?.length ? `；${a.validation.errors.map(escape).join('；')}` : ''}${a.error ? `；${escape(a.error.message)}` : ''}</p>`).join('')}`;
  }).join('')}</details>`;
}
function planningDetails(run) {
  if (!run.planning) return '';
  const dynamic = run.planning.strategy === 'dynamic';
  return `<details class="planning-details"><summary>规划方式 · ${dynamic ? '开放工具规划' : '固定技能流程'}${dynamic ? ' · 已调整 ' + escape(run.planning.revision) + ' 次' : ''}</summary><p>${escape(run.planning.reason)}</p>${dynamic ? run.steps.map(s => `<p>${escape(s.id)} · ${escape(s.toolId)}<br>数据：${s.datasetIds.map(escape).join(' / ')}<br>依赖：${s.dependsOn.map(escape).join(' / ') || '无'}<br>参数：${escape(JSON.stringify(s.parameters))}</p>`).join('') : ''}</details>`;
}
function runCard(id) {
  const run = state.runs.get(id);
  if (!run) return '<div class="typing">正在读取工具执行状态…</div>';
  return `<div class="run-card"><div class="run-header"><span>⌘ ${escape(run.skill?.name ?? names[run.operation])}</span><span class="run-status ${escape(run.status)}">${({ queued: '等待执行', running: '正在执行', succeeded: '✓ 已完成', failed: '执行失败' })[run.status]}</span></div>${planningDetails(run)}<div class="run-steps">${run.steps.map(s => `<span class="step ${escape(s.status)}">${s.status === 'succeeded' ? '✓' : s.status === 'failed' ? '×' : '◌'} ${escape(s.title ?? names[s.operation])}</span>`).join('')}</div>${validationDetails(run)}<div class="run-inputs">输入 ${run.datasetIds.length} 景 · ${run.datasetIds.map(escape).join(' / ')}</div>${run.report ? `<details><summary>任务报告 · ${escape(run.report.title)}</summary><p>${escape(run.report.goal)}</p>${run.report.findings.map(f => `<p>${escape(f)}</p>`).join('')}${run.report.limitations.map(l => `<p>${escape(l)}</p>`).join('')}</details>` : ''}${preview(state.artifacts.get(run.artifacts.at(-1)?.id))}<div class="artifact-links">${run.artifacts.map(a => `<a class="artifact-link" href="${escape(a.href)}" target="_blank" rel="noopener"><span>▤ ${escape(names[a.operation])} · JSON 产物</span><span>${a.provenance.synthetic ? '模拟' : '真实'} ↗</span></a>`).join('')}</div><details data-detail="${escape(id)}"><summary>执行记录 · ${run.events.length} 条</summary><div class="event-list">${run.events.map(e => `<div class="event"><time>${escape(new Date(e.time).toLocaleTimeString('zh-CN'))}</time>${escape(e.message)}</div>`).join('')}</div></details></div>`;
}
function messageRuns(message) { return message.kind === 'summary' ? '' : (message.runIds ?? []).map(runCard).join(''); }
function renderSession({ scroll = false } = {}) {
  const messages = state.session?.messages ?? [];
  const scroller = $('#conversation-scroll');
  const nearBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 100;
  const openDetails = new Set([...document.querySelectorAll('details[data-detail][open]')].map(d => d.dataset.detail));
  $('#welcome').hidden = messages.length > 0;
  $('#messages').hidden = !messages.length;
  $('#messages').innerHTML = messages.map(m => `<article class="message ${escape(m.role)}"><div class="message-avatar">◈</div><div class="message-body"><div class="message-author">Terra Agent <time>${escape(new Date(m.createdAt).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }))}</time></div><div class="message-content">${escape(m.content)}</div>${m.datasetIds?.length ? `<div class="message-selection">${m.datasetIds.map(id => `<span>▧ ${escape(id)}</span>`).join('')}</div>` : ''}${m.status === 'running' ? '<div class="typing"><i></i><i></i><i></i> 正在编排与执行工具</div>' : ''}${messageRuns(m)}${m.datasets ? `<div class="catalog-results">${m.datasets.map(d => `<div class="catalog-result"><div><strong>${escape(d.source)} · ${escape(d.acquiredAt.slice(0, 10))}</strong><small>${escape(d.id)} · ${escape(d.resolution)} m</small></div><button data-select="${escape(d.id)}">${state.selected.has(d.id) ? '已选择 ✓' : '选择数据'}</button></div>`).join('')}</div>` : ''}${m.suggestions ? `<div class="message-actions">${m.suggestions.map(p => `<button class="suggestion" data-prompt="${escape(p)}">${escape(p)} ↗</button>`).join('')}</div>` : ''}</div></article>`).join('');
  document.querySelectorAll('details[data-detail]').forEach(d => { d.open = openDetails.has(d.dataset.detail); });
  state.busy = messages.some(m => m.status === 'running');
  updateComposer();
  const memories = state.session?.memories ?? [];
  $('#memory-count').textContent = `${memories.length} 条`;
  $('#memories').innerHTML = memories.length ? memories.slice(-5).reverse().map(m => `<div class="memory"><strong>${escape(names[m.operation])}</strong>${escape(m.summary)}</div>`).join('') : '<p class="muted">完成一次分析后，将在这里形成摘要。</p>';
  const latestRun = [...messages].reverse().flatMap(m => [...(m.runIds ?? [])].reverse()).map(id => state.runs.get(id)).find(Boolean);
  $('#context-size').textContent = latestRun ? `${(latestRun.contextBytes / 1000).toFixed(1)} / 24 KB` : '0 / 24 KB';
  $('#context-json').textContent = latestRun ? JSON.stringify(latestRun.context, null, 2) : '尚无分析任务';
  if (scroll || nearBottom) scroller.scrollTop = scroller.scrollHeight;
}
async function hydrate(session, generation) {
  const runIds = [...new Set(session.messages.flatMap(m => m.runIds ?? []))];
  const runs = await Promise.all(runIds.map(id => {
    const cached = state.runs.get(id);
    return cached && ['succeeded', 'failed'].includes(cached.status) ? cached : api(`/api/runs/${id}`);
  }));
  if (generation !== state.generation) return;
  for (const run of runs) state.runs.set(run.id, run);
  const refs = runs.filter(r => r.status === 'succeeded').map(r => r.artifacts.at(-1)).filter(a => a && !state.artifacts.has(a.id));
  const artifacts = await Promise.all(refs.map(a => api(a.href)));
  if (generation !== state.generation) return;
  for (const artifact of artifacts) state.artifacts.set(artifact.id, artifact);
  state.session = session;
  renderSession();
}
async function poll(generation) {
  while (generation === state.generation && state.session?.messages.some(m => m.status === 'running')) {
    await new Promise(resolve => setTimeout(resolve, 450));
    if (generation !== state.generation) return;
    const session = await api(`/api/sessions/${state.session.id}`);
    await hydrate(session, generation);
  }
  if (generation === state.generation) await renderHistory();
}
async function renderHistory() {
  const sessions = await api('/api/sessions');
  $('#history-count').textContent = sessions.length;
  $('#history').innerHTML = sessions.length ? sessions.map(s => `<button class="history-item ${state.session?.id === s.id ? 'active' : ''}" data-session="${escape(s.id)}"><span class="history-dot">${s.busy ? '◌' : '◷'}</span><span>${escape(s.title)}</span></button>`).join('') : '<p class="history-empty">你的分析对话会保存在这里</p>';
}
async function openSession(id) {
  if (state.sending) return;
  const generation = ++state.generation;
  try {
    error('');
    const session = await api(`/api/sessions/${id}`);
    if (generation !== state.generation) return;
    await hydrate(session, generation);
    if (generation !== state.generation) return;
    renderSession({ scroll: true });
    await renderHistory();
    localStorage.setItem('terra-session', id);
    await poll(generation);
  } catch (e) { if (generation === state.generation) error(`读取对话失败：${e.message}`); }
}
$('#history').addEventListener('click', event => { const button = event.target.closest('[data-session]'); if (button) openSession(button.dataset.session); });
document.addEventListener('click', event => {
  const suggestion = event.target.closest('[data-prompt]');
  if (suggestion) fillPrompt(suggestion.dataset.prompt);
  const selection = event.target.closest('[data-select]');
  if (selection) { state.selected.add(selection.dataset.select); renderDatasets(); renderSession(); }
});
$('#new-session').addEventListener('click', () => {
  if (state.sending) return;
  state.generation++;
  state.session = null;
  state.busy = false;
  state.selected.clear();
  localStorage.removeItem('terra-session');
  $('#prompt').value = '';
  error('');
  renderDatasets();
  renderSession();
  renderHistory().catch(e => error(e.message));
  $('#prompt').focus();
});
$('#chat-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (state.busy || state.sending || !$('#prompt').value.trim()) return;
  const generation = state.generation;
  const text = $('#prompt').value.trim();
  state.sending = true;
  updateComposer();
  error('');
  try {
    const response = await api('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ message: text, datasetIds: [...state.selected], ...(state.session ? { sessionId: state.session.id } : {}) }) });
    if (generation !== state.generation) return;
    state.session = response.session;
    state.selected.clear();
    renderDatasets();
    localStorage.setItem('terra-session', response.sessionId);
    $('#prompt').value = '';
    renderSession({ scroll: true });
    await hydrate(response.session, generation);
    await renderHistory();
  } catch (e) { if (generation === state.generation) error(`发送失败：${e.message}`); }
  finally { state.sending = false; updateComposer(); }
  try { await poll(generation); } catch (e) { if (generation === state.generation) error(`状态更新失败：${e.message}。可从左侧重新打开对话。`); }
});
async function init() {
  updateComposer();
  try {
    const [health, catalog, skills, models] = await Promise.all([api('/api/health'), api('/api/datasets'), api('/api/skills'), api('/api/models')]);
    modelOptions = models;
    renderModelOptions();
    $('#health').textContent = health.status === 'ok' ? `已连接 · ${health.llm?.enabled ? health.llm.model : '规则规划'} · ${health.runtime ?? 'Python'}` : '服务异常';
    state.datasets = catalog.datasets;
    $('#dataset-count').textContent = state.datasets.length;
    renderDatasets();
    const icons = ['▦', '⌖', '⇄', '⊞', '⌁'];
    $('#skills').innerHTML = skills.map((s, i) => `<article class="skill"><h3><span>${icons[i % icons.length]}</span>${escape(s.name)}</h3><p>${escape(s.description)}</p><div class="skill-bottom"><span>v${escape(s.version)} · ${s.steps.length} 步</span><button data-prompt="${escape(s.prompt || prompts[s.operation])}">发起任务 ↗</button></div></article>`).join('');
    await renderHistory();
    const saved = localStorage.getItem('terra-session');
    if (saved) await openSession(saved);
  } catch (e) { $('#health').textContent = '连接失败'; error(e.message); }
}
function renderModelOptions() {
  const categories = {demo: '离线演示', local: '本地 / 内网推理', online: '在线 API'};
  for (const [group, selectId, key] of [['planners', 'planner-profile', 'plannerId'], ['tools', 'tools-profile', 'toolsId']]) {
    const select = $('#' + selectId);
    select.innerHTML = Object.entries(categories).map(([category, label]) => `<optgroup label="${escape(label)}">${modelOptions[group].filter(p => p.category === category).map(p => `<option value="${escape(p.id)}">${escape(p.name)}${p.configReady ? '' : ' · 待配置'}</option>`).join('')}</optgroup>`).join('');
    select.value = modelOptions.selection[key];
  }
  $('#model-notice').textContent = modelOptions.notice ?? '配置就绪不代表服务已连接；切换时不发送推理请求。';
  const selected = modelOptions.tools.find(p => p.id === modelOptions.selection.toolsId);
  $('#model-note').textContent = `遥感模型：${selected?.name}。Houston 使用真实 MFT 分类；其他示例数据与结果按模拟标记显示。`;
  updateModelInfo();
}
function updateModelInfo() {
  let ready = true;
  for (const [group, id] of [['planners', 'planner-profile'], ['tools', 'tools-profile']]) {
    const profile = modelOptions[group].find(p => p.id === $('#' + id).value);
    $('#' + id + '-info').innerHTML = `<p>${escape(profile?.description)}</p><small class="${profile?.configReady ? 'profile-ready' : 'profile-missing'}">${profile?.configReady ? '●' : '○'} ${escape(profile?.status)}</small>`;
    ready = ready && Boolean(profile?.configReady);
  }
  $('#apply-models').disabled = !ready || state.switchingModels;
}
$('#planner-profile').addEventListener('change', updateModelInfo);
$('#tools-profile').addEventListener('change', updateModelInfo);
$('#close-model-dialog').addEventListener('click', () => $('#model-dialog').close());
$('#switch-models').addEventListener('click', async () => {
  $('#model-error').hidden = true;
  try {
    modelOptions = await api('/api/models');
    renderModelOptions();
    $('#model-dialog').showModal();
  } catch (e) { error(`读取模型方案失败：${e.message}`); }
});
$('#model-form').addEventListener('submit', async event => {
  event.preventDefault();
  state.switchingModels = true;
  updateComposer(); updateModelInfo();
  $('#apply-models').textContent = '正在切换…';
  $('#model-error').hidden = true;
  try {
    modelOptions = await api('/api/models/select', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({plannerId:$('#planner-profile').value, toolsId:$('#tools-profile').value})});
    renderModelOptions();
    const health = await api('/api/health');
    $('#health').textContent = `已连接 · ${health.llm?.enabled ? health.llm.model : '规则规划'} · ${health.runtime}`;
    const selected = modelOptions.tools.find(p => p.id === modelOptions.selection.toolsId);
    $('#model-note').textContent = `遥感模型：${selected?.name}。Houston 使用真实 MFT 分类；其他示例数据与结果按模拟标记显示。`;
    $('#model-dialog').close();
  } catch (e) {
    $('#model-error').textContent = `切换失败，原模型方案保留：${e.message}`;
    $('#model-error').hidden = false;
  } finally {
    state.switchingModels = false;
    $('#apply-models').textContent = '应用模型方案';
    updateComposer(); updateModelInfo();
  }
});
init();

const $ = (id) => document.getElementById(id);

const state = {
  folders: [],
  folderId: '',
  itemId: '',
  segments: [],
  currentSegment: -1,
  readerJobs: [],
  replyConfig: null,
  settings: null,
  voices: [],
  devices: [],
  aliyunLoaded: false,
};

const SEGMENT_PATTERN = /[，,、；;\n]+/;
const PAGE_STATE_LABELS = {
  idle: '未连接',
  connecting: '连接中',
  loading: '页面加载中',
  live: '已进入直播间',
  login_required: '需要扫码登录',
  retrying: '重试中',
  ended: '直播已结束',
  error: '出错',
};
const ROLE_LABELS = {
  reader: '朗读',
  preview: '试听',
  'auto-reply-comment': '弹幕回复',
  'auto-reply-event': '事件回复',
};
const STATUS_LABELS = {
  queued: '排队中',
  running: '进行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
};
const EVENT_LABELS = { comment: '弹幕', enter: '进场', like: '点赞', follow: '关注', gift: '礼物' };

let toastTimer = null;

function toast(message, isError = false) {
  const node = $('toast');
  node.textContent = message;
  node.classList.toggle('error', isError);
  node.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.add('hidden'), 4000);
}

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch (error) {
    data = { detail: text };
  }
  if (!response.ok) {
    const detail = (data && (data.detail || data.message)) || `请求失败（HTTP ${response.status}）`;
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data;
}

function splitSegments(text) {
  return (text || '')
    .split(SEGMENT_PATTERN)
    .map((part) => part.trim())
    .filter(Boolean);
}

function currentFolder() {
  return state.folders.find((folder) => folder.id === state.folderId) || null;
}

function currentItem() {
  const folder = currentFolder();
  if (!folder) return null;
  return (folder.items || []).find((item) => item.id === state.itemId) || null;
}

// ---- scripts ---------------------------------------------------------
async function loadScripts() {
  const data = await api('GET', '/api/scripts');
  state.folders = data.folders || [];
  if (!currentFolder()) state.folderId = state.folders.length ? state.folders[0].id : '';
  if (!currentItem()) {
    const folder = currentFolder();
    state.itemId = folder && folder.items && folder.items.length ? folder.items[0].id : '';
  }
  renderFolders();
  renderItems();
  renderEditor();
  renderSegments();
}

function renderFolders() {
  const tabs = $('folder-tabs');
  tabs.innerHTML = '';
  state.folders.forEach((folder) => {
    const button = document.createElement('button');
    button.className = 'folder-tab' + (folder.id === state.folderId ? ' active' : '');
    button.textContent = `${folder.name}（${(folder.items || []).length}）`;
    button.onclick = () => {
      state.folderId = folder.id;
      state.itemId = folder.items && folder.items.length ? folder.items[0].id : '';
      state.currentSegment = -1;
      state.readerJobs = [];
      renderFolders();
      renderItems();
      renderEditor();
      renderSegments();
    };
    tabs.appendChild(button);
  });
}

function renderItems() {
  const list = $('item-list');
  list.innerHTML = '';
  const folder = currentFolder();
  (folder ? folder.items || [] : []).forEach((item) => {
    const li = document.createElement('li');
    li.className = 'clickable' + (item.id === state.itemId ? ' active' : '');
    li.textContent = item.title;
    li.onclick = () => {
      state.itemId = item.id;
      state.currentSegment = -1;
      state.readerJobs = [];
      renderItems();
      renderEditor();
      renderSegments();
    };
    list.appendChild(li);
  });
  if (!folder || !(folder.items || []).length) {
    const empty = document.createElement('li');
    empty.className = 'meta';
    empty.textContent = '这个分组还没有话术';
    list.appendChild(empty);
  }
}

function renderEditor() {
  const item = currentItem();
  $('item-title').value = item ? item.title : '';
  $('item-text').value = item ? item.text : '';
}

function renderSegments() {
  const list = $('segment-list');
  const segments = state.segments.length ? state.segments : splitSegments($('item-text').value);
  list.innerHTML = '';
  segments.forEach((segment, index) => {
    const li = document.createElement('li');
    if (index === state.currentSegment) li.className = 'current';
    else if (state.currentSegment > index) li.className = 'done';
    li.textContent = segment;
    list.appendChild(li);
  });
}

async function saveItem() {
  const title = $('item-title').value.trim();
  const text = $('item-text').value;
  if (!text.trim()) return toast('话术内容不能为空', true);
  try {
    if (state.itemId) {
      await api('PATCH', `/api/scripts/folders/${state.folderId}/items/${state.itemId}`, { title, text });
    } else {
      const item = await api('POST', `/api/scripts/folders/${state.folderId}/items`, { title, text });
      state.itemId = item.id;
    }
    state.segments = [];
    state.currentSegment = -1;
    await loadScripts();
    toast('话术已保存');
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteItem() {
  if (!state.itemId) return toast('没有选中的话术', true);
  try {
    await api('DELETE', `/api/scripts/folders/${state.folderId}/items/${state.itemId}`);
    state.itemId = '';
    state.segments = [];
    await loadScripts();
    toast('话术已删除');
  } catch (error) {
    toast(error.message, true);
  }
}

async function addFolder() {
  const name = $('new-folder-name').value.trim();
  if (!name) return toast('请填写分组名称', true);
  try {
    const folder = await api('POST', '/api/scripts/folders', { name });
    state.folderId = folder.id;
    state.itemId = '';
    $('new-folder-name').value = '';
    await loadScripts();
  } catch (error) {
    toast(error.message, true);
  }
}

async function renameFolder() {
  const name = $('new-folder-name').value.trim();
  if (!state.folderId || !name) return toast('请先填写新的分组名称', true);
  try {
    await api('PATCH', `/api/scripts/folders/${state.folderId}`, { name });
    $('new-folder-name').value = '';
    await loadScripts();
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteFolder() {
  if (!state.folderId) return;
  try {
    await api('DELETE', `/api/scripts/folders/${state.folderId}`);
    state.folderId = '';
    state.itemId = '';
    await loadScripts();
  } catch (error) {
    toast(error.message, true);
  }
}

// ---- reader ----------------------------------------------------------
async function playReader(startIndex) {
  const item = currentItem();
  if (!item) return toast('请先选择一条话术', true);
  try {
    const data = await api('POST', '/api/reader/play', {
      folder_id: state.folderId,
      item_id: item.id,
      start_index: startIndex,
    });
    state.segments = data.segments;
    state.readerJobs = data.jobs || [];
    state.currentSegment = data.start_index;
    renderSegments();
    toast(`已加入队列，从第 ${data.start_index + 1} 段开始，共 ${data.segments.length} 段`);
  } catch (error) {
    toast(error.message, true);
  }
}

function stepSegment(delta) {
  const total = state.segments.length || splitSegments($('item-text').value).length;
  if (!total) return toast('没有可朗读的内容', true);
  const base = state.currentSegment < 0 ? 0 : state.currentSegment;
  const target = Math.max(0, Math.min(total - 1, base + delta));
  playReader(target);
}

async function stopReader() {
  try {
    await api('POST', '/api/reader/stop');
  } catch (error) {
    toast(error.message, true);
  }
  state.readerJobs = [];
  state.currentSegment = -1;
  $('reader-progress').style.width = '0%';
  renderSegments();
}

async function previewSegment() {
  const segments = state.segments.length ? state.segments : splitSegments($('item-text').value);
  const index = state.currentSegment < 0 ? 0 : state.currentSegment;
  const text = segments[index];
  if (!text) return toast('没有可试听的内容', true);
  try {
    await api('POST', '/api/speech', { text, role: 'preview' });
  } catch (error) {
    toast(error.message, true);
  }
}

function updateReaderProgress(queue) {
  const current = queue.current;
  const reading = current && current.meta && current.meta.source === 'reader';
  if (reading) {
    state.currentSegment = current.meta.segment_index;
    $('reader-progress').style.width = `${current.progress || 0}%`;
    renderSegments();
    return;
  }
  if (state.readerJobs.length && queue.pending === 0) {
    state.readerJobs = [];
    $('reader-progress').style.width = '100%';
  }
}

// ---- voices, devices, settings --------------------------------------
async function loadVoices() {
  const data = await api('GET', '/api/voices');
  state.voices = data.voices || [];
  const select = $('voice-select');
  select.innerHTML = '';
  state.voices.forEach((voice) => {
    const option = document.createElement('option');
    option.value = voice.id;
    option.textContent = `${voice.name}（${voice.suffix}）`;
    select.appendChild(option);
  });
  const custom = document.createElement('option');
  custom.value = 'custom';
  custom.textContent = '自定义参考音频';
  select.appendChild(custom);
}

async function loadDevices() {
  const data = await api('GET', '/api/devices');
  state.devices = data.devices || [];
  const select = $('device-select');
  select.innerHTML = '';
  if (!state.devices.length) {
    const option = document.createElement('option');
    option.value = '';
    option.textContent = '未检测到音频输出设备';
    select.appendChild(option);
    return;
  }
  state.devices.forEach((device) => {
    const option = document.createElement('option');
    option.value = device.id === 'system-default' ? 'system-default' : device.name;
    option.textContent = device.id === 'system-default' ? `系统默认扬声器（${device.device_name || ''}）` : device.name;
    select.appendChild(option);
  });
}

async function loadSettings() {
  state.settings = await api('GET', '/api/settings');
  applySettings();
}

// ---- aliyun cloned voices --------------------------------------------
async function loadAliyunVoices() {
  try {
    const data = await api('GET', '/api/aliyun/voices');
    renderAliyunVoices(data.voices || []);
  } catch (error) {
    /* engine may not be aliyun yet */
  }
}

function renderAliyunVoices(voices) {
  const list = $('aliyun-voice-list');
  list.innerHTML = '';
  voices.forEach((voice) => {
    const li = document.createElement('li');
    const tag = document.createElement('span');
    tag.className = 'tag ' + (voice.source === 'managed' ? 'ok' : '');
    tag.textContent = voice.source === 'managed' ? '克隆' : '配置';
    const name = document.createElement('span');
    name.textContent = ` ${voice.name} `;
    const id = document.createElement('span');
    id.className = 'meta';
    id.textContent = voice.id;
    li.append(tag, name, id);
    if (voice.source === 'managed') {
      const remove = document.createElement('button');
      remove.textContent = '删除';
      remove.style.float = 'right';
      remove.onclick = async () => {
        try {
          await api('DELETE', `/api/aliyun/voices/${encodeURIComponent(voice.id)}`);
          await loadAliyunVoices();
          await loadVoices();
          await loadSettings();
          toast('音色已删除');
        } catch (error) {
          toast(error.message, true);
        }
      };
      li.appendChild(remove);
    }
    list.appendChild(li);
  });
  if (!voices.length) {
    const empty = document.createElement('li');
    empty.className = 'meta';
    empty.textContent = '还没有克隆音色：先在 Voice Studio 控制台克隆，再把音色 ID 粘贴到上方';
    list.appendChild(empty);
  }
}

async function addAliyunVoice() {
  const id = $('aliyun-voice-id').value.trim();
  const name = $('aliyun-voice-name').value.trim();
  if (!id) return toast('请粘贴音色 ID', true);
  toast('正在用该音色合成验证，需要几秒钟…');
  try {
    await api('POST', '/api/aliyun/voices', { id, name });
    $('aliyun-voice-id').value = '';
    $('aliyun-voice-name').value = '';
    await loadAliyunVoices();
    await loadVoices();
    await loadSettings();
    toast('音色已添加，可在上方音色下拉中选择');
  } catch (error) {
    toast(error.message, true);
  }
}

function applySettings() {
  const settings = state.settings;
  const voiceSelect = $('voice-select');
  if (![...voiceSelect.options].some((option) => option.value === settings.voice_id)) {
    const option = document.createElement('option');
    option.value = settings.voice_id;
    option.textContent = '（已保存的音色）';
    voiceSelect.appendChild(option);
  }
  voiceSelect.value = settings.voice_id;
  $('custom-reference').value = settings.custom_reference || '';

  const deviceSelect = $('device-select');
  if (![...deviceSelect.options].some((option) => option.value === settings.output_device)) {
    const option = document.createElement('option');
    option.value = settings.output_device;
    option.textContent = `${settings.output_device}（未检测到）`;
    deviceSelect.appendChild(option);
  }
  deviceSelect.value = settings.output_device;

  $('option-speed').value = settings.options.speed;
  $('option-stability').value = settings.options.stability;
  $('option-steps').value = settings.options.quality_steps;
  $('option-volume').value = settings.options.volume;
  syncOptionLabels();
}

function syncOptionLabels() {
  $('speed-value').textContent = Number($('option-speed').value).toFixed(2);
  $('steps-value').textContent = $('option-steps').value;
  $('volume-value').textContent = Number($('option-volume').value).toFixed(2);
}

async function saveSettings() {
  try {
    state.settings = await api('PUT', '/api/settings', {
      voice_id: $('voice-select').value,
      custom_reference: $('custom-reference').value.trim(),
      output_device: $('device-select').value,
      options: {
        speed: Number($('option-speed').value),
        stability: $('option-stability').value,
        quality_steps: Number($('option-steps').value),
        language: 'zh',
        volume: Number($('option-volume').value),
      },
    });
    applySettings();
    toast('设置已保存');
  } catch (error) {
    toast(error.message, true);
  }
}

// ---- live room -------------------------------------------------------
async function connectLive() {
  const url = $('live-url').value.trim();
  if (!url) return toast('请先填写直播间链接', true);
  toast('正在连接直播间，首次打开浏览器需要几秒…');
  try {
    const status = await api('POST', '/api/live/connect', {
      url,
      visible: $('live-visible').checked,
    });
    renderLive(status);
    if (status.page_state === 'error') toast(status.error || '连接失败', true);
  } catch (error) {
    toast(error.message, true);
  }
}

async function disconnectLive() {
  try {
    renderLive(await api('POST', '/api/live/disconnect'));
  } catch (error) {
    toast(error.message, true);
  }
}

function renderLive(collector) {
  $('live-state').textContent = PAGE_STATE_LABELS[collector.page_state] || collector.page_state;
  $('live-room').textContent = collector.room_id || '-';
  $('live-received').textContent = collector.received || 0;
  $('live-error').textContent = collector.error || '';
  $('live-error').classList.toggle('error', Boolean(collector.error));

  const badge = $('live-badge');
  const label = PAGE_STATE_LABELS[collector.page_state] || collector.page_state;
  badge.textContent = `直播间：${label}`;
  badge.className =
    'badge ' +
    (collector.page_state === 'live'
      ? 'ok'
      : collector.page_state === 'error' || collector.page_state === 'ended'
        ? 'bad'
        : collector.connected
          ? 'warn'
          : '');
}

async function loadEvents() {
  try {
    const data = await api('GET', '/api/live/reply/events');
    renderEvents(data.events || []);
  } catch (error) {
    /* polling errors stay silent */
  }
}

function renderEvents(events) {
  const list = $('event-list');
  list.innerHTML = '';
  events.slice(0, 40).forEach((event) => {
    const li = document.createElement('li');
    const tag = document.createElement('span');
    tag.className = 'tag ' + (event.accepted ? 'ok' : 'skip');
    tag.textContent = EVENT_LABELS[event.event_type] || event.event_type;
    const head = document.createElement('div');
    head.textContent = `${event.viewer || '观众'}：${event.message}`;
    const tail = document.createElement('div');
    tail.className = 'meta';
    tail.textContent = event.accepted ? `播报：${event.reply}` : `跳过：${event.reason}`;
    li.append(tag, head, tail);
    list.appendChild(li);
  });
  if (!events.length) {
    const empty = document.createElement('li');
    empty.className = 'meta';
    empty.textContent = '还没有弹幕';
    list.appendChild(empty);
  }
}

// ---- auto reply ------------------------------------------------------
async function loadReplyConfig() {
  state.replyConfig = await api('GET', '/api/live/reply/config');
  applyReplyConfig();
}

function applyReplyConfig() {
  const config = state.replyConfig;
  $('reply-enabled').checked = Boolean(config.enabled);
  $('reply-rhythm').value = config.rhythm;
  $('reply-flow').value = config.flow_strategy;
  $('reply-queue-size').value = config.max_queue_size;
  $('reply-mention').checked = Boolean(config.mention_name);
  $('reply-max-chars').value = config.max_reply_chars;
  renderPresets();
}

function renderPresets() {
  const list = $('preset-list');
  list.innerHTML = '';
  const presets = state.replyConfig.preset_replies || [];
  presets.forEach((preset, index) => {
    const li = document.createElement('li');
    const tag = document.createElement('span');
    tag.className = 'tag ok';
    tag.textContent = preset.keyword;
    const text = document.createElement('span');
    text.textContent = preset.reply;
    const remove = document.createElement('button');
    remove.textContent = '删除';
    remove.style.float = 'right';
    remove.onclick = () => {
      presets.splice(index, 1);
      saveReplyConfig();
    };
    li.append(tag, text, remove);
    list.appendChild(li);
  });
  if (!presets.length) {
    const empty = document.createElement('li');
    empty.className = 'meta';
    empty.textContent = '还没有关键词预设，弹幕不会触发回复';
    list.appendChild(empty);
  }
}

async function saveReplyConfig() {
  const config = state.replyConfig;
  config.enabled = $('reply-enabled').checked;
  config.rhythm = $('reply-rhythm').value;
  config.flow_strategy = $('reply-flow').value;
  config.max_queue_size = Number($('reply-queue-size').value);
  config.mention_name = $('reply-mention').checked;
  config.max_reply_chars = Number($('reply-max-chars').value);
  try {
    state.replyConfig = await api('PUT', '/api/live/reply/config', config);
    applyReplyConfig();
    toast('自动回复规则已保存');
  } catch (error) {
    toast(error.message, true);
  }
}

async function addPreset() {
  const keyword = $('preset-keyword').value.trim();
  const reply = $('preset-reply').value.trim();
  if (!keyword || !reply) return toast('关键词和播报内容都要填写', true);
  state.replyConfig.preset_replies.push({ keyword, reply, enabled: true });
  $('preset-keyword').value = '';
  $('preset-reply').value = '';
  await saveReplyConfig();
}

async function toggleReply(running) {
  try {
    await api('POST', running ? '/api/live/reply/start' : '/api/live/reply/stop');
    await poll();
  } catch (error) {
    toast(error.message, true);
  }
}

function renderReplyBadge(reply) {
  const badge = $('reply-badge');
  badge.textContent = `自动回复：${reply.running ? '运行中' : '未启动'}`;
  badge.className = 'badge ' + (reply.running ? 'ok' : '');
  $('reply-toggle').textContent = reply.running ? '停止自动回复' : '启动自动回复';
  $('reply-toggle').dataset.running = reply.running ? '1' : '0';
}

// ---- queue and engine ------------------------------------------------
function renderEngine(engine) {
  const map = {
    ready: ['语音引擎：就绪', 'ok'],
    loading: ['语音引擎：模型加载中', 'warn'],
    stopped: ['语音引擎：未启动', ''],
    unconfigured: ['语音引擎：未配置', 'warn'],
    error: ['语音引擎：异常', 'bad'],
  };
  const [text, cls] = map[engine.state] || ['语音引擎：未知', ''];
  const badge = $('engine-badge');
  badge.textContent = text;
  badge.className = `badge ${cls}`;
  const message = engine.message + (engine.last_error ? `｜最近错误：${engine.last_error}` : '');
  $('engine-message').textContent = message;
  $('engine-message').classList.toggle('error', engine.state === 'error');

  const aliyun = engine.kind === 'aliyun';
  $('aliyun-voice-panel').classList.toggle('hidden', !aliyun);
  if (aliyun && !state.aliyunLoaded) {
    state.aliyunLoaded = true;
    loadAliyunVoices();
  }
}

function renderQueue(queue) {
  const current = queue.current;
  $('queue-summary').textContent =
    `排队 ${queue.pending} 条` + (current ? `，当前：${ROLE_LABELS[current.role] || current.role}` : '');
  const list = $('queue-list');
  list.innerHTML = '';
  (queue.jobs || []).slice(0, 12).forEach((job) => {
    const li = document.createElement('li');
    const tag = document.createElement('span');
    tag.className = 'tag ' + (job.status === 'completed' ? 'ok' : job.status === 'failed' ? 'skip' : '');
    tag.textContent = ROLE_LABELS[job.role] || job.role;
    const text = document.createElement('div');
    text.textContent = job.text;
    const meta = document.createElement('div');
    meta.className = 'meta';
    meta.textContent = `${STATUS_LABELS[job.status] || job.status} · ${job.message}`;
    li.append(tag, text, meta);
    list.appendChild(li);
  });
  if (!(queue.jobs || []).length) {
    const empty = document.createElement('li');
    empty.className = 'meta';
    empty.textContent = '队列为空';
    list.appendChild(empty);
  }
}

async function poll() {
  try {
    const data = await api('GET', '/api/status');
    renderEngine(data.engine);
    renderLive(data.collector);
    renderQueue(data.queue);
    renderReplyBadge(data.reply);
    updateReaderProgress(data.queue);
  } catch (error) {
    /* the backend may be restarting */
  }
}

// ---- wiring ----------------------------------------------------------
function bind() {
  $('live-connect').onclick = connectLive;
  $('live-disconnect').onclick = disconnectLive;
  $('reply-toggle').onclick = () => toggleReply($('reply-toggle').dataset.running !== '1');
  $('reply-save').onclick = saveReplyConfig;
  $('preset-add').onclick = addPreset;

  $('folder-add').onclick = addFolder;
  $('folder-rename').onclick = renameFolder;
  $('folder-delete').onclick = deleteFolder;
  $('item-new').onclick = () => {
    state.itemId = '';
    state.segments = [];
    state.currentSegment = -1;
    renderItems();
    renderEditor();
    renderSegments();
  };
  $('item-save').onclick = saveItem;
  $('item-delete').onclick = deleteItem;
  $('item-text').oninput = () => {
    state.segments = [];
    renderSegments();
  };

  $('reader-play').onclick = () => playReader(0);
  $('reader-prev').onclick = () => stepSegment(-1);
  $('reader-next').onclick = () => stepSegment(1);
  $('reader-preview').onclick = previewSegment;
  $('reader-stop').onclick = stopReader;

  $('settings-save').onclick = saveSettings;
  $('aliyun-voice-add').onclick = addAliyunVoice;
  $('option-speed').oninput = syncOptionLabels;
  $('option-steps').oninput = syncOptionLabels;
  $('option-volume').oninput = syncOptionLabels;
  $('device-test').onclick = async () => {
    try {
      const result = await api('POST', '/api/devices/test', { device: $('device-select').value });
      toast(`测试音已播放到：${result.device}`);
    } catch (error) {
      toast(error.message, true);
    }
  };
  $('engine-start').onclick = async () => {
    toast('正在启动语音引擎，模型加载需要一段时间…');
    try {
      renderEngine(await api('POST', '/api/engine/start'));
    } catch (error) {
      toast(error.message, true);
    }
  };
  $('engine-stop').onclick = async () => {
    try {
      await api('POST', '/api/engine/stop');
      await poll();
    } catch (error) {
      toast(error.message, true);
    }
  };
  $('queue-stop').onclick = async () => {
    try {
      const result = await api('POST', '/api/speech/stop');
      toast(`已停止 ${result.cancelled} 条播报`);
    } catch (error) {
      toast(error.message, true);
    }
  };

  document.addEventListener('keydown', (event) => {
    const tag = (event.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
    if (event.code === 'Space') {
      event.preventDefault();
      if (state.readerJobs.length) stopReader();
      else playReader(0);
    } else if (event.code === 'ArrowLeft') {
      event.preventDefault();
      stepSegment(-1);
    } else if (event.code === 'ArrowRight') {
      event.preventDefault();
      stepSegment(1);
    }
  });
}

async function init() {
  bind();
  try {
    await loadVoices();
    await loadDevices();
    await loadSettings();
    await loadScripts();
    await loadReplyConfig();
  } catch (error) {
    toast(error.message, true);
  }
  await poll();
  await loadEvents();
  setInterval(poll, 1000);
  setInterval(loadEvents, 2000);
}

init();

/** dman 扩展弹窗逻辑 */

const $ = (id) => document.getElementById(id);

async function init() {
  const { settings } = await chrome.runtime.sendMessage({ type: 'dman:get-settings' });
  $('serverUrl').value = settings.serverUrl || '';
  $('token').value = settings.token || '';

  const manifest = chrome.runtime.getManifest();
  $('ver').textContent = `多连接分段下载器 · 扩展 v${manifest.version}`;

  // 没填令牌时尝试自动获取（桌面程序在运行就能自动连通）
  if (!settings.token) {
    const r = await chrome.runtime.sendMessage({ type: 'dman:ensure-token' });
    if (r && r.settings && r.settings.token) {
      $('token').value = r.settings.token;
    }
  }

  refreshStatus();
}

async function refreshStatus() {
  const box = $('status');
  const list = $('tasks');
  list.innerHTML = '';

  const data = await chrome.runtime.sendMessage({ type: 'dman:get-status' });
  if (!data || !data.ok) {
    box.className = 'status err';
    box.textContent = '无法连接 dman，请确认程序已启动且令牌正确';
    return;
  }
  const tasks = data.tasks || [];
  const running = tasks.filter((t) => t.state === '下载中' || t.state === '排队中');
  box.className = 'status ok';
  box.textContent = running.length
    ? `dman 正在运行，${running.length} 个任务进行中`
    : 'dman 正在运行，当前没有进行中的任务';

  for (const t of tasks.slice(0, 20)) {
    const div = document.createElement('div');
    div.className = 'task';
    const nm = document.createElement('span');
    nm.className = 'nm';
    nm.textContent = t.name || t.url;
    nm.title = t.url;
    const st = document.createElement('span');
    st.className = 'st';
    st.textContent = t.state === '下载中' ? `${Math.round(t.progress)}%` : t.state;
    div.appendChild(nm);
    div.appendChild(st);
    list.appendChild(div);
  }
}

$('save').addEventListener('click', async () => {
  await chrome.runtime.sendMessage({
    type: 'dman:save-settings',
    patch: {
      serverUrl: $('serverUrl').value.trim(),
      token: $('token').value.trim(),
    },
  });
  refreshStatus();
});

$('grab').addEventListener('click', async () => {
  await chrome.runtime.sendMessage({ type: 'dman:grab-page' });
  setTimeout(refreshStatus, 800);
});

$('options').addEventListener('click', (e) => {
  e.preventDefault();
  chrome.runtime.openOptionsPage();
});

init();

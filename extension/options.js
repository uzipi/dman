/** dman 扩展设置页逻辑 */

const $ = (id) => document.getElementById(id);

async function init() {
  const { settings } = await chrome.runtime.sendMessage({ type: 'dman:get-settings' });
  $('serverUrl').value = settings.serverUrl || '';
  $('token').value = settings.token || '';
  $('enabled').checked = settings.enabled !== false;
  $('autoCapture').checked = settings.autoCapture !== false;
}

$('save').addEventListener('click', async () => {
  const msg = $('msg');
  msg.className = 'msg';
  msg.textContent = '保存中…';

  const res = await chrome.runtime.sendMessage({
    type: 'dman:save-settings',
    patch: {
      serverUrl: $('serverUrl').value.trim(),
      token: $('token').value.trim(),
      enabled: $('enabled').checked,
      autoCapture: $('autoCapture').checked,
    },
  });

  if (res && res.settings) {
    // 顺带验证能不能连上桌面程序
    const status = await chrome.runtime.sendMessage({ type: 'dman:get-status' });
    if (status && status.ok) {
      msg.textContent = '已保存，连接正常';
    } else {
      msg.className = 'msg err';
      msg.textContent = '已保存，但连不上桌面程序，请检查它是否已启动、地址与令牌是否正确';
    }
  } else {
    msg.className = 'msg err';
    msg.textContent = '保存失败';
  }
});

init();

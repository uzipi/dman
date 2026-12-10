/**
 * dman 浏览器助手 —— 后台服务工作线程
 *
 * 职责：
 * 1. 通过 webRequest 监听浏览器发出的请求，捕获真实请求头与 Cookie；
 * 2. 提供右键菜单「用 dman 下载」「复制链接地址」；
 * 3. 与本地 dman 服务通信，把下载任务送过去。
 *
 * 关键点：请求头只能从 webRequest 拿到。
 * 页面里的 fetch/XHR 请求，其 Cookie、Referer、Authorization 等头
 * 在浏览器安全策略下 JS 是读不到的，只有 webRequest 监听能拿到。
 */

const DEFAULTS = {
  serverUrl: 'http://127.0.0.1:9210',
  token: '',
  enabled: true,
  autoCapture: true,
};

const state = {
  settings: { ...DEFAULTS },
  // 记录最近捕获到的请求头，供右键菜单取用
  lastHeaders: new Map(),
  // 记录页面里的资源列表，供「一键抓取」使用
  pageResources: new Map(),
  // 请求头捕获是否可用，以及失败原因
  captureActive: false,
  captureError: '',
};

// ---------------------------------------------------------------- 设置

async function loadSettings() {
  const stored = await chrome.storage.local.get(DEFAULTS);
  state.settings = { ...DEFAULTS, ...stored };
  return state.settings;
}

/** 初始化：读设置 + 注册请求头捕获。 */
async function init() {
  await loadSettings();
  registerHeaderCapture();
  await autoFetchToken();
  buildMenus();
}

async function saveSettings(patch) {
  state.settings = { ...state.settings, ...patch };
  await chrome.storage.local.set(state.settings);
  return state.settings;
}

chrome.runtime.onInstalled.addListener(() => { init(); });

chrome.runtime.onStartup.addListener(() => { init(); });

// 扩展启动后也尝试一次，覆盖「桌面程序晚于扩展启动」的情况

/**
 * service worker 保活。
 *
 * MV3 的 worker 空闲约 30 秒就会被休眠，休眠期间 webRequest 监听器
 * 不再工作，也就抓不到请求头了。
 *
 * setInterval 在 SW 休眠后不会可靠触发，必须用 chrome.alarms：
 * 它由浏览器管理，到点会把 worker 唤醒。
 */
function keepAlive() {
  try {
    if (chrome.alarms) {
      chrome.alarms.create('dman-keepalive', { periodInMinutes: 0.4 });
      chrome.alarms.onAlarm.addListener((alarm) => {
        if (alarm.name === 'dman-keepalive') {
          // 访问 API 保持活跃；顺便补注册一次监听器
          chrome.storage.local.get('token', () => {
            if (!state.captureActive) registerHeaderCapture();
          });
        }
      });
      return;
    }
  } catch (e) {
    console.warn('[dman] alarms 不可用，退回定时器', e);
  }
  setInterval(() => chrome.storage.local.get('token', () => {}), 20000);
}
keepAlive();

// service worker 启动时立即初始化。
// 必须在这里注册 webRequest 监听器，否则等用户点扩展图标才注册就太迟了。
init();

/**
 * 自动从本地 dman 取得访问令牌。
 * 用户不必手动复制粘贴——只要桌面程序在运行就能自动连通。
 */
async function autoFetchToken() {
  const { serverUrl, token } = state.settings;
  if (token) return token;
  // 依次尝试常用端口：桌面程序端口被占用时会自动顺延
  const bases = [serverUrl];
  for (const p of [9210, 9211, 9212, 9213, 9214]) {
    const u = `http://127.0.0.1:${p}`;
    if (!bases.includes(u)) bases.push(u);
  }
  for (const base of bases) {
    try {
      const resp = await fetch(`${base}/api/token`, {
        method: 'GET',
        headers: { Origin: 'chrome-extension://' },
      });
      if (!resp.ok) continue;
      const data = await resp.json();
      if (data && data.ok && data.token) {
        await saveSettings({ token: data.token, serverUrl: base });
        return data.token;
      }
    } catch (e) {
      // 该端口没有服务，继续试下一个
    }
  }
  return null;
}

// ---------------------------------------------------------------- 菜单

function buildMenus() {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: 'dman-download',
      title: '用 dman 下载此链接',
      contexts: ['link', 'image', 'video', 'audio', 'page'],
    });
    chrome.contextMenus.create({
      id: 'dman-copy-link',
      title: '复制链接地址（交给 dman）',
      contexts: ['link', 'image', 'video', 'audio'],
    });
    chrome.contextMenus.create({
      id: 'dman-grab-page',
      title: '一键抓取本页资源',
      contexts: ['page'],
    });
  });
}

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId === 'dman-download') {
    const url = info.linkUrl || info.srcUrl || info.pageUrl;
    await sendToDman({
      url,
      headers: await collectHeaders(info.linkUrl || info.srcUrl || info.pageUrl),
      source: 'menu',
    });
  } else if (info.menuItemId === 'dman-copy-link') {
    const url = info.linkUrl || info.srcUrl;
    if (url) {
      await chrome.tabs.sendMessage(tab.id, {
        type: 'dman:copy-to-clipboard',
        text: url,
      }).catch(() => {});
    }
  } else if (info.menuItemId === 'dman-grab-page') {
    await grabPage(tab);
  }
});

// ---------------------------------------------------------------- 捕获请求头

/**
 * 监听请求，缓存每个 URL 最近一次的请求头。
 * 只保留可能影响下载结果的几个头，其余丢弃。
 */
const KEEP_HEADERS = [
  'cookie',
  'referer',
  'user-agent',
  'authorization',
  'accept',
  'accept-language',
  'origin',
  'sec-fetch-site',
  'sec-fetch-mode',
  'sec-fetch-dest',
];

/**
 * 注册 webRequest 监听器，用于捕获请求头。
 *
 * 必须放在 try/catch 里，且失败不能影响其它功能：
 * Chromium 在某些情况下（如用户未授予「读取请求头」权限、
 * 或 Edge 的策略限制）会让注册直接抛错，若不兜住，
 * 整个 service worker 都会启动失败，扩展等于废了。
 */
function registerHeaderCapture() {
  try {
    if (chrome.webRequest && chrome.webRequest.onBeforeSendHeaders) {
      chrome.webRequest.onBeforeSendHeaders.addListener(
        (details) => {
          if (!state.settings.enabled || !state.settings.autoCapture) {
            return {};
          }
          const hdrs = {};
          for (const h of details.requestHeaders || []) {
            const name = h.name.toLowerCase();
            if (KEEP_HEADERS.includes(name) && h.value) {
              hdrs[h.name] = h.value;
            }
          }
          if (Object.keys(hdrs).length > 0) {
            state.lastHeaders.set(details.url, hdrs);
            // 控制内存占用，只保留最近 500 条
            if (state.lastHeaders.size > 500) {
              const oldest = state.lastHeaders.keys().next().value;
              state.lastHeaders.delete(oldest);
            }
          }
          return {};
        },
        // extraHeaders 是拿到 Cookie 的关键：
        // 不开这个，Chromium 会把 Cookie 放在「不可见」的一组里，监听器拿不到。
        // 注意：extraHeaders 必须作为第三个参数（数组）传，
        // 写在 filter 对象里会报 "Unexpected property: 'extraHeaders'"。
        { urls: ['<all_urls>'], types: ['xmlhttprequest', 'main_frame', 'sub_frame'] },
        ['extraHeaders']
      );
      state.captureActive = true;
    }
  } catch (e) {
    // 拿不到请求头不影响「复制链接下载」等基本功能
    state.captureActive = false;
    state.captureError = String((e && e.message) || e);
    console.warn('[dman] 无法启用请求头捕获：', state.captureError);
  }
  globalThis.dmanCaptureActive = state.captureActive;
  globalThis.dmanCaptureError = state.captureError || '';
}

/** 取某个 URL 捕获到的请求头。 */
function pickHeaders(url) {
  if (!url) return {};
  const h = state.lastHeaders.get(url);
  return h ? { ...h } : {};
}

/**
 * 读取指定 URL 的 Cookie。
 *
 * 这是拿到「真实 Cookie」最可靠的办法：
 * Chromium 从 72 版起，webRequest 的 requestHeaders 里不再包含 Cookie，
 * 只有 cookies API 能稳定拿到。
 */
async function pickCookies(url) {
  if (!url || !chrome.cookies) return '';
  try {
    const cookies = await chrome.cookies.getAll({ url });
    if (!cookies || !cookies.length) return '';
    return cookies.map((c) => `${c.name}=${c.value}`).join('; ');
  } catch (e) {
    return '';
  }
}

/**
 * 汇总某个 URL 的完整请求头：Cookie 走 cookies API，
 * 其余（Referer、User-Agent 等）走 webRequest 缓存。
 */
async function collectHeaders(url) {
  const out = { ...pickHeaders(url) };
  if (!out.Cookie && !out.cookie) {
    const ck = await pickCookies(url);
    if (ck) out.Cookie = ck;
  }
  return out;
}

// ---------------------------------------------------------------- 一键抓取

/** 从页面里收集所有看起来像下载资源的链接。 */
const GRAB_RE = /\.(zip|rar|7z|tar|gz|bz2|xz|exe|msi|apk|dmg|pkg|deb|rpm|iso|img|cab|apk|ipa|jar|war|mp4|mkv|avi|mov|flv|wmv|mkv|webm|mp3|flac|wav|aac|ogg|m4a|pdf|epub|doc|docx|xls|xlsx|ppt|pptx|psd|ai|cdr|sketch|fig)(\?|#|$)/i;

async function grabPage(tab) {
  let resources = [];
  try {
    const res = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: collectResources,
      args: [GRAB_RE.source],
    });
    if (res && res[0] && res[0].result) {
      resources = res[0].result;
    }
  } catch (e) {
    console.warn('[dman] 抓取页面资源失败', e);
    notify('dman', '抓取失败：' + (e && e.message ? e.message : String(e)));
    return;
  }

  if (!resources.length) {
    notify('dman', '本页没有发现可下载的资源');
    return;
  }

  let ok = 0;
  let fail = 0;
  for (const item of resources) {
    const r = await sendToDman({
      url: item.url,
      headers: await collectHeaders(item.url),
      source: 'grab',
      name: item.name,
    });
    if (r.ok) ok++;
    else fail++;
  }
  notify('dman', `已提交 ${ok} 个资源${fail ? `，${fail} 个失败` : ''}`);
}

/** 供其它上下文调用：抓取指定标签页的资源并返回清单。 */
async function grabPageResources(tabId) {
  const res = await chrome.scripting.executeScript({
    target: { tabId },
    func: collectResources,
    args: [GRAB_RE.source],
  });
  return (res && res[0] && res[0].result) || [];
}

// 挂到全局，方便在扩展页面或自动化测试里直接调用。
// MV3 的 service worker 是模块作用域，顶层函数不在 globalThis 上。
globalThis.dmanGrab = grabPage;
globalThis.dmanCollect = grabPageResources;
globalThis.dmanPickHeaders = pickHeaders;
globalThis.dmanCollectHeaders = collectHeaders;
// 诊断用：看请求头捕获是否可用、失败原因
globalThis.dmanCaptureActive = false;
globalThis.dmanCaptureError = '';
globalThis.dmanSettings = () => state.settings;

/** 在页面上下文里执行，收集资源链接。注入到页面才能访问 DOM。 */
function collectResources(reSource) {
  const re = new RegExp(reSource, 'i');
  const out = [];
  const seen = new Set();

  const push = (url, name) => {
    if (!url || seen.has(url)) return;
    if (!/^https?:/i.test(url)) return;
    if (!re.test(url) && !/\.(?:php|asp|aspx|cgi|action|download|dl)(?:\?|$)/i.test(url)) {
      return;
    }
    seen.add(url);
    out.push({ url, name: name || '' });
  };

  // <a download> 与普通链接
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.href;
    const hasDownloadAttr = a.hasAttribute('download');
    const text = (a.textContent || a.title || '').trim().slice(0, 80);
    if (hasDownloadAttr || re.test(href)) {
      push(href, text);
    }
  }
  // <img src>、<video>、<audio>、<source>
  for (const el of document.querySelectorAll('img[src],video[src],audio[src],source[src]')) {
    push(el.src, el.getAttribute('alt') || '');
  }
  // <embed>/<object> 的数据地址
  for (const el of document.querySelectorAll('embed[src],object[data]')) {
    push(el.src || el.data, '');
  }
  return out;
}

// ---------------------------------------------------------------- 与本地服务通信

async function sendToDman(payload) {
  const { serverUrl, token } = state.settings;
  if (!token) {
    notify('dman', '尚未配置访问令牌，请点击扩展图标完成设置');
    return { ok: false, error: '未配置令牌' };
  }
  try {
    const resp = await fetch(`${serverUrl}/api/download`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Dman-Token': token,
      },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (data.ok) {
      notify('dman', `已加入下载队列：${data.name || ''}`);
      return data;
    }
    notify('dman', `提交失败：${data.error || resp.status}`);
    return data;
  } catch (e) {
    notify('dman', `无法连接 dman（${serverUrl}），请确认程序已启动`);
    return { ok: false, error: String(e) };
  }
}

/** 读取当前页面的 dman 任务状态。 */
async function fetchStatus() {
  const { serverUrl, token } = state.settings;
  if (!token) return null;
  try {
    const resp = await fetch(`${serverUrl}/api/status`, {
      headers: { 'X-Dman-Token': token },
    });
    if (!resp.ok) return null;
    return await resp.json();
  } catch (e) {
    return null;
  }
}

function notify(title, message) {
  try {
    chrome.notifications.create({
      type: 'basic',
      iconUrl: 'icons/icon128.png',
      title,
      message,
    });
  } catch (e) {
    console.log('[dman]', title, message);
  }
}

// ---------------------------------------------------------------- 消息通道

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    switch (msg.type) {
      case 'dman:get-settings':
        sendResponse({ settings: await loadSettings() });
        break;
      case 'dman:ensure-token': {
        // 弹窗打开时调一下：桌面程序若晚于扩展启动，这里能补上令牌
        await autoFetchToken();
        sendResponse({ settings: state.settings });
        break;
      }
      case 'dman:save-settings':
        sendResponse({ settings: await saveSettings(msg.patch || {}) });
        break;
      case 'dman:download-url': {
        // 页面里点「用 dman 下载」
        const r = await sendToDman({
          url: msg.url,
          headers: await collectHeaders(msg.url),
          source: 'page',
        });
        sendResponse(r);
        break;
      }
      case 'dman:get-status': {
        const s = await fetchStatus();
        sendResponse(s || { ok: false, tasks: [] });
        break;
      }
      case 'dman:grab-page': {
        await grabPage(sender.tab);
        sendResponse({ ok: true });
        break;
      }
      default:
        sendResponse({ ok: false, error: '未知消息' });
    }
  })();
  return true; // 异步响应
});

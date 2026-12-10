/**
 * dman 浏览器助手 —— 页面脚本
 *
 * 作用：
 * 1. 在链接旁注入「用 dman 下载」按钮；
 * 2. 提供「复制链接地址」功能；
 * 3. 响应后台的复制请求。
 *
 * 注意：本脚本无法读到 Cookie 等敏感请求头，
 * 那些由后台的 webRequest 监听捕获后按 URL 匹配。
 */

(function () {
  'use strict';

  // 标记脚本已执行，便于排查。
  // 顺便把扩展 ID 写进去——页面主世界拿不到 chrome.runtime.id，
  // 但 content script 在隔离世界里能拿到。
  try {
    document.documentElement.setAttribute('data-dman-ext', 'loaded');
    document.documentElement.setAttribute('data-dman-ext-id', chrome.runtime.id);
  } catch (e) { /* 忽略 */ }

  const BTN_CLASS = 'dman-ext-btn';

  // 按钮图标用 CSS 背景图，不往 DOM 里插 SVG 源码。
  // 原因：insertAdjacentHTML/innerHTML 解析 SVG 时，页面若有 CSP 或样式冲突，
  // 可能渲染异常；而 textContent 只会把 SVG 当纯文本显示出来。
  // data URI 完全绕开 HTML 解析，表现稳定。
  const ICON_BG =
    "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' " +
    "viewBox='0 0 16 16' fill='none'%3E%3Cpath d='M8 1v8m0 0L5 6m3 3l3-3M2 12v1a1 1 0 001 1h10a1 1 0 001-1v-1' " +
    "stroke='%23ffffff' stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E\")";

  function isDownloadLike(a) {
    const href = a.getAttribute('href') || '';
    return (
      a.hasAttribute('download') ||
      /\.(zip|rar|7z|tar|gz|exe|msi|apk|dmg|pkg|iso|mp4|mkv|avi|mov|mp3|flac|wav|pdf|epub|doc|docx|xls|xlsx|ppt|pptx|psd)(?:\?|#|$)/i.test(href)
    );
  }

  /**
   * 发消息给后台，失败时重试。
   *
   * MV3 的 service worker 会被浏览器休眠。若点击时它正在启动，
   * 第一条消息可能送不到（通道还没建立），表现为「点了没反应」。
   * 这里带重试，保证用户点击一定能送达。
   */
  function sendDownload(url, attempt) {
    attempt = attempt || 0;
    chrome.runtime.sendMessage({ type: 'dman:download-url', url }, (resp) => {
      if (chrome.runtime.lastError) {
        if (attempt < 4) {
          setTimeout(() => sendDownload(url, attempt + 1), 300 * (attempt + 1));
        } else {
          showToast('提交失败，请检查 dman 是否已启动');
        }
        return;
      }
      if (resp && resp.ok === false && resp.error) {
        showToast('提交失败：' + resp.error);
      }
    });
  }

  function makeButton(url, title) {
    const btn = document.createElement('a');
    btn.className = BTN_CLASS;
    btn.href = '#';
    btn.title = title || '用 dman 下载';
    // 图标走 CSS 背景，按钮本身不塞任何文本节点，
    // 避免在页面上显示出图标源码。
    btn.setAttribute('aria-label', title || '用 dman 下载');
    Object.assign(btn.style, {
      display: 'inline-flex',
      alignItems: 'center',
      justifyContent: 'center',
      width: '18px',
      height: '18px',
      marginLeft: '4px',
      borderRadius: '3px',
      background: '#2f6fed',
      backgroundImage: ICON_BG,
      backgroundRepeat: 'no-repeat',
      backgroundPosition: 'center',
      backgroundSize: '12px 12px',
      textDecoration: 'none',
      verticalAlign: 'middle',
      cursor: 'pointer',
      flexShrink: '0',
    });
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      sendDownload(url);
    });
    return btn;
  }

  /** 在页面上找一个能放按钮的容器。 */
  function anchorFor(a) {
    // 优先放进链接本身的父容器 —— 绝大多数页面（列表项、段落、导航条）都能放
    const parent = a.parentElement;
    if (!parent) return null;
    const display = window.getComputedStyle(parent).display;
    // display 为 inline 系或 flex 时按钮能正常并排显示
    if (display === 'inline' || display === 'inline-block' || display === 'flex' ||
        display === 'inline-flex') {
      return parent;
    }
    // 其它情况（list-item、block 等）也可以放，
    // 只要不是表格单元格那种会撑坏布局的
    if (display === 'table-cell') return null;
    return parent;
  }

  function inject() {
    // 已经处理过的链接跳过
    const links = document.querySelectorAll('a[href]');
    let count = 0;
    for (const a of links) {
      if (a.dataset.dmanInjected) continue;
      if (!isDownloadLike(a)) continue;
      const href = a.href;
      if (!/^https?:/i.test(href)) continue;

      const holder = anchorFor(a);
      if (!holder) continue;

      const btn = makeButton(href, '用 dman 下载');
      holder.appendChild(btn);
      a.dataset.dmanInjected = '1';
      count++;
    }
    return count;
  }

  // 页面内容变化后重新注入（用节流避免频繁扫描）
  let timer = null;
  const observer = new MutationObserver(() => {
    if (timer) return;
    timer = setTimeout(() => {
      timer = null;
      try {
        inject();
      } catch (e) {
        /* 忽略 */
      }
    }, 500);
  });

  function start() {
    try {
      inject();
      observer.observe(document.body, { childList: true, subtree: true });
    } catch (e) {
      console.warn('[dman] 注入失败', e);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }

  // 响应后台的复制请求
  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (msg && msg.type === 'dman:copy-to-clipboard') {
      const text = msg.text || '';
      const done = () => {
        sendResponse({ ok: true });
        try {
          showToast('已复制：' + text);
        } catch (e) {
          /* 忽略 */
        }
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
      } else {
        fallbackCopy(text, done);
      }
      return true;
    }
    return false;
  });

  function fallbackCopy(text, cb) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand('copy');
    } catch (e) {
      /* 忽略 */
    }
    document.body.removeChild(ta);
    cb && cb();
  }

  function showToast(text) {
    const el = document.createElement('div');
    el.textContent = text;
    Object.assign(el.style, {
      position: 'fixed',
      right: '16px',
      bottom: '16px',
      zIndex: '2147483647',
      maxWidth: '360px',
      padding: '8px 12px',
      borderRadius: '4px',
      background: 'rgba(32,32,32,.92)',
      color: '#fff',
      font: '12px/1.5 system-ui, sans-serif',
      boxShadow: '0 2px 8px rgba(0,0,0,.3)',
    });
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 2600);
  }
})();

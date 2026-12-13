import { startSessionRestore } from './browser-session.js';
window.__appBootstrapped = false;

const APP_ASSET_VERSION = '20261203-code-improvements-4';
let mount = document.getElementById('appMount');
if (!startSessionRestore()) void fetch('/api/health', { cache: 'no-store' }).catch(() => null);

async function loadApplicationView() {
  const [response, { initializeTheme }] = await Promise.all([
    fetch(`views/app-shell.html?v=${APP_ASSET_VERSION}`),
    import(`./theme.js?v=${APP_ASSET_VERSION}`),
  ]);
  if (!response.ok) throw new Error(`無法載入畫面元件：HTTP ${response.status}`);

  const source = new DOMParser().parseFromString(await response.text(), 'text/html');
  const applicationMain = source.querySelector('main.app-shell');
  if (!applicationMain) throw new Error('畫面元件缺少 main.app-shell');

  const loadedShell = document.importNode(applicationMain, true);
  mount.replaceWith(loadedShell);
  mount = loadedShell;
  initializeTheme();
  await import(`./main.js?v=${APP_ASSET_VERSION}`);
  performance.measure('sanqing:app-ready', { start: 0, end: performance.now() });
}

loadApplicationView().catch((error) => {
  console.error(error);
  mount.replaceChildren();
  const panel = document.createElement('section');
  panel.className = 'panel card';
  const title = document.createElement('h1');
  title.textContent = '系統畫面載入失敗';
  const detail = document.createElement('p');
  detail.className = 'sub';
  detail.textContent = '請確認網路連線後再試一次。';
  const retry = document.createElement('button');
  retry.className = 'btn primary';
  retry.type = 'button';
  retry.textContent = '重新載入';
  retry.addEventListener('click', () => window.location.reload(), { once: true });
  panel.append(title, detail, retry);
  mount.append(panel);
  retry.focus();
});

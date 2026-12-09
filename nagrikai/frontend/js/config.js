/**
 * Configurable API Base URL for NagrikAI Frontend.
 *
 * Resolution order:
 * 1. Explicit runtime global: window.NAGRIKAI_CONFIG?.API_BASE_URL
 * 2. On localhost / 127.0.0.1 / file://: the ?api=https://... query override, else
 *    the local backend http://127.0.0.1:8000 (the meta tag is ignored locally)
 * 3. On the hosted site: meta tag in index.html <meta name="nagrikai-api-base" content="https://..." />
 * 4. Same-origin ('') when deployed behind a reverse proxy.
 */

const DEFAULT_LOCAL_BACKEND = 'http://127.0.0.1:8000';
const LOCAL_HOSTS = ['localhost', '127.0.0.1', '0.0.0.0'];

function normalizeUrl(raw) {
  if (!raw || typeof raw !== 'string') return '';
  const trimmed = raw.trim().replace(/\/+$/, '');
  if (/^https?:\/\/[^/\s]+/i.test(trimmed)) {
    return trimmed;
  }
  return '';
}

export function getApiBaseUrl() {
  if (typeof window !== 'undefined') {
    const winCfg = window.NAGRIKAI_CONFIG && window.NAGRIKAI_CONFIG.API_BASE_URL;
    const fromWin = normalizeUrl(winCfg);
    if (fromWin) return fromWin;

    const host = window.location.hostname;
    const proto = window.location.protocol;
    const isLocal = proto === 'file:' || LOCAL_HOSTS.includes(host);

    // Only on localhost: on the live site a shared ?api= link could send logins
    // and uploaded ID documents to someone else's server.
    if (isLocal) {
      const fromQuery = normalizeUrl(new URLSearchParams(window.location.search).get('api'));
      // Local development always talks to the local backend, never to the deployed
      // one named in the <meta> tag below (which is for the hosted site).
      return fromQuery || DEFAULT_LOCAL_BACKEND;
    }

    const meta = document.querySelector('meta[name="nagrikai-api-base"]');
    const fromMeta = normalizeUrl(meta ? meta.getAttribute('content') : '');
    if (fromMeta) return fromMeta;
  }
  return '';
}

export function isServerTtsPreferred() {
  if (typeof window !== 'undefined' && window.NAGRIKAI_CONFIG) {
    return Boolean(window.NAGRIKAI_CONFIG.SERVER_TTS_ENABLED);
  }
  return false;
}

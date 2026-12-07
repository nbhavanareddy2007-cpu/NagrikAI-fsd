/**
 * Configurable API Base URL for NagrikAI Frontend.
 *
 * Resolution order:
 * 1. Explicit runtime global: window.NAGRIKAI_CONFIG?.API_BASE_URL
 * 2. Meta tag in index.html: <meta name="nagrikai-api-base" content="https://..." />
 * 3. URL query override (?api=https://...) for quick staging testing (http/https only)
 * 4. Local development fallback: http://localhost:8000 when running on localhost / 127.0.0.1 / file://
 * 5. Same-origin ('') when deployed behind a reverse proxy.
 */

const DEFAULT_LOCAL_BACKEND = 'http://localhost:8000';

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

    try {
      const params = new URLSearchParams(window.location.search);
      const fromQuery = normalizeUrl(params.get('api'));
      if (fromQuery) return fromQuery;
    } catch {
      // ignore invalid URL search params
    }

    const meta = document.querySelector('meta[name="nagrikai-api-base"]');
    const fromMeta = normalizeUrl(meta ? meta.getAttribute('content') : '');
    if (fromMeta) return fromMeta;

    const host = window.location.hostname;
    const proto = window.location.protocol;
    if (
      proto === 'file:' ||
      host === 'localhost' ||
      host === '127.0.0.1' ||
      host === '0.0.0.0'
    ) {
      return DEFAULT_LOCAL_BACKEND;
    }
  }
  return '';
}

export function isServerTtsPreferred() {
  if (typeof window !== 'undefined' && window.NAGRIKAI_CONFIG) {
    return Boolean(window.NAGRIKAI_CONFIG.SERVER_TTS_ENABLED);
  }
  return false;
}

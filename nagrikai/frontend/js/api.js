import { getApiBaseUrl } from './config.js';
import { getAuthToken } from './state.js';

function getErrorMessage(path, status, data) {
  const detail = data && (data.error || data.detail);
  const message =
    typeof detail === 'string'
      ? detail
      : Array.isArray(detail)
        ? detail
            .map((item) => (item && typeof item.msg === 'string' ? item.msg : ''))
            .filter(Boolean)
            .join(' ')
        : '';

  // Older backends send no error code; only then guess the reason from the text.
  // With a code the caller shows the matching translated message.
  if (path === '/api/documents/analyze' && !(data && data.code)) {
    const providerError = message.toLowerCase();
    if (/gemini_api_key|gemini_model/.test(providerError)) {
      return 'AI analysis is not configured correctly on the backend. Please contact the administrator.';
    }
    if (status === 403 || /403|permission_denied/.test(providerError)) {
      return 'Gemini could not authorize the analysis request. Please try again later or contact the administrator.';
    }
    if (status === 429 || /429|resource_exhausted|quota exceeded/.test(providerError)) {
      return 'The AI service is receiving too many requests or has reached its quota. Please wait a moment and try again.';
    }
    if (status === 503 || /503|unavailable|overloaded/.test(providerError)) {
      return 'The AI service is temporarily unavailable. Please try again in a few minutes.';
    }
  }

  return message || `Request failed (${status})`;
}

export class ApiError extends Error {
  constructor(message, status, code = '') {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    // Stable machine-readable reason (e.g. 'pdf_password_required') when the backend sends one.
    this.code = code;
  }
}

let onUnauthorized = null;

/** Called when the backend rejects our token (expired, or password changed elsewhere). */
export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn;
}

async function request(path, options = {}) {
  const baseUrl = getApiBaseUrl();
  const headers = { ...(options.headers || {}) };
  const token = getAuthToken();

  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (!(options.body instanceof FormData) && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }

  let response;
  try {
    response = await fetch(`${baseUrl}${path}`, {
      ...options,
      headers,
    });
  } catch {
    throw new Error(
      `Cannot connect to NagrikAI backend (${baseUrl || 'same-origin'}). Please ensure FastAPI is running.`
    );
  }

  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && token && onUnauthorized) {
    onUnauthorized();
  }
  if (!response.ok) {
    throw new ApiError(
      getErrorMessage(path, response.status, data),
      response.status,
      (data && typeof data.code === 'string' && data.code) || ''
    );
  }
  return data;
}

export const api = {
  getSystemStatus() {
    return request('/api/system/status');
  },

  register(payload) {
    return request('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  verifyEmail(payload) {
    return request('/api/auth/verify-email', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  resendVerification(payload) {
    return request('/api/auth/resend-verification', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  login(payload) {
    return request('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  requestPasswordReset(payload) {
    return request('/api/auth/request-password-reset', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  resetPassword(payload) {
    return request('/api/auth/reset-password', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  getProfile() {
    return request('/api/users/me');
  },

  updateProfile(payload) {
    return request('/api/users/me', {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },

  updateLanguage(preferred_language) {
    return request('/api/users/me/language', {
      method: 'PUT',
      body: JSON.stringify({ preferred_language }),
    });
  },

  updateNotificationPreferences(payload) {
    return request('/api/users/me/notification-preferences', {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },

  savePushSubscription(payload) {
    return request('/api/users/me/push-subscriptions', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  removePushSubscription(endpoint) {
    return request('/api/users/me/push-subscriptions', {
      method: 'DELETE',
      body: JSON.stringify({ endpoint }),
    });
  },

  updatePassword(payload) {
    return request('/api/users/me/password', {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },

  analyzeDocument(payload) {
    const formData = new FormData();
    formData.append('file', payload.file);
    formData.append('selected_state', payload.selected_state);
    formData.append('language', payload.language);
    if (payload.confirm_detected_state) {
      formData.append('confirm_detected_state', 'true');
    }
    if (payload.pdf_password) {
      formData.append('pdf_password', payload.pdf_password);
    }
    return request('/api/documents/analyze', {
      method: 'POST',
      body: formData,
    });
  },

  listAnalyses() {
    return request('/api/analyses');
  },

  getAnalysis(id, language) {
    const query = language ? `?language=${encodeURIComponent(language)}` : '';
    return request(`/api/analyses/${encodeURIComponent(id)}${query}`);
  },

  translateAnalysis(id, language) {
    return request(`/api/analyses/${encodeURIComponent(id)}/translate`, {
      method: 'POST',
      body: JSON.stringify({ language }),
    });
  },

  askDocumentQuestion(id, question, language) {
    return request(`/api/analyses/${encodeURIComponent(id)}/ask`, {
      method: 'POST',
      body: JSON.stringify({ question, language }),
    });
  },

  // Future extensible server-side TTS endpoint (returns 501 while TTS_PROVIDER=browser_web_speech)
  speakText(text, language, signal) {
    return request('/api/tts/speak', {
      method: 'POST',
      body: JSON.stringify({ text, language }),
      signal,
    });
  },

  deleteAnalysis(id) {
    return request(`/api/analyses/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    });
  },

  listReminders() {
    return request('/api/reminders');
  },

  listNotifications() {
    return request('/api/notifications');
  },

  markNotificationRead(id) {
    return request(`/api/notifications/${encodeURIComponent(id)}/read`, {
      method: 'PATCH',
    });
  },

  markAllNotificationsRead() {
    return request('/api/notifications/read-all', {
      method: 'PATCH',
    });
  },

  createReminder(payload) {
    return request('/api/reminders', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  updateReminder(id, payload) {
    return request(`/api/reminders/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },

  toggleCompleteReminder(id) {
    return request(`/api/reminders/${encodeURIComponent(id)}/complete`, {
      method: 'PATCH',
    });
  },

  deleteReminder(id) {
    return request(`/api/reminders/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    });
  },

  listOfficialSources(state = '', query = '') {
    const params = new URLSearchParams();
    if (state) params.set('state', state);
    if (query) params.set('q', query);
    const qs = params.toString();
    return request(`/api/official-sources${qs ? `?${qs}` : ''}`);
  },
};

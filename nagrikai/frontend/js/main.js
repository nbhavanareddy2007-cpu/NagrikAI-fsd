import { getState, getAuthToken, setAuthToken, setState, subscribe } from './state.js';
import { api, ApiError, setUnauthorizedHandler } from './api.js';
import { disableBrowserPush } from './browserPush.js';
import { loadLandingPortals, renderLandingPage } from './components/landing.js';
import { renderAuthPages } from './components/auth.js';
import {
  loadDirectoryPortals,
  refreshWorkspaceData,
  renderDashboard,
  startNotificationPolling,
  stopNotificationPolling,
} from './components/dashboard.js';
import { cleanupVoiceAssistant } from './components/voiceAssistant.js';
import { UI_TRANSLATIONS } from './i18n.js';

const appRoot = document.getElementById('app');

function clearSession(patch = {}) {
  const st = getState();
  cleanupVoiceAssistant();
  stopNotificationPolling();
  setAuthToken(null);
  if (st.filePreviewUrl) URL.revokeObjectURL(st.filePreviewUrl);
  setState({
    user: null,
    view: 'landing',
    activeTab: 'overview',
    analyses: [],
    reminders: [],
    notificationLogs: [],
    notifications: [],
    notificationUnreadCount: 0,
    selectedState: '',
    selectedFile: null,
    filePreviewUrl: '',
    activeAnalysis: null,
    historyViewing: null,
    authPendingEmail: '',
    authResetRequested: false,
    ...patch,
  });
}

const handlers = {
  onChangeLanguage(lang) {
    setState({ language: lang });
  },

  onNavigateAuth(mode) {
    cleanupVoiceAssistant();
    setAuthToken(null);
    setState({
      view: mode,
      authError: '',
      authInfo: '',
      authPendingEmail: '',
      authResetRequested: false,
    });
  },

  onAuthenticated(user, token) {
    setAuthToken(token);
    setState({
      user,
      view: 'dashboard',
      activeTab: 'overview',
      language: user.preferred_language || getState().language,
      authLoading: false,
      authError: '',
      authInfo: '',
      authPendingEmail: '',
      authResetRequested: false,
    });
    void refreshWorkspaceData();
    void loadDirectoryPortals();
    startNotificationPolling();
  },

  async onLogout() {
    const st = getState();
    if (st.analyzing) return;
    const t = UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English;
    if (!window.confirm(t.logoutConfirmMsg)) return;

    // Stop push alerts to this device for the account that is logging out.
    try {
      await disableBrowserPush();
    } catch {
      // not subscribed, or offline: logging out matters more
    }
    clearSession();
  },
};

setUnauthorizedHandler(() => {
  if (!getAuthToken()) return;
  const t = UI_TRANSLATIONS[getState().language] || UI_TRANSLATIONS.English;
  clearSession({ view: 'login', authInfo: t.sessionExpiredMsg, authError: '' });
});

function renderApp() {
  if (!appRoot) return;
  const st = getState();

  if (st.user && st.view === 'dashboard') {
    renderDashboard(appRoot, handlers);
    return;
  }

  if (['login', 'signup', 'verify-email', 'reset-password'].includes(st.view)) {
    renderAuthPages(appRoot, handlers);
    return;
  }

  renderLandingPage(appRoot, handlers);
}

subscribe(renderApp);

async function restoreSession() {
  const token = getAuthToken();
  if (!token) return;
  try {
    const res = await api.getProfile();
    if (
      res &&
      res.user &&
      getAuthToken() === token &&
      getState().view === 'landing'
    ) {
      handlers.onAuthenticated(res.user, token);
    }
  } catch (err) {
    // Drop the token only when the server rejects it (401 is also handled globally;
    // 404 means the account is gone). After a network or server error, keep it so
    // the next page load can still restore the session.
    const rejected = err instanceof ApiError && (err.status === 401 || err.status === 404);
    if (rejected && getAuthToken() === token) {
      setAuthToken(null);
    }
  }
}

// Bootstrap initial view, restore a session kept across a refresh, and fetch public portals
renderApp();
void restoreSession();
void loadLandingPortals();

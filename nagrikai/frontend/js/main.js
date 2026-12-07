import { getState, getAuthToken, setAuthToken, setState, subscribe } from './state.js';
import { loadLandingPortals, renderLandingPage } from './components/landing.js';
import { renderAuthPages } from './components/auth.js';
import { loadDirectoryPortals, refreshWorkspaceData, renderDashboard } from './components/dashboard.js';
import { cleanupVoiceAssistant } from './components/voiceAssistant.js';
import { UI_TRANSLATIONS } from './i18n.js';

const appRoot = document.getElementById('app');

const handlers = {
  onChangeLanguage(lang) {
    setState({ language: lang });
  },

  onNavigateAuth(mode) {
    cleanupVoiceAssistant();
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
  },

  onLogout() {
    const st = getState();
    if (st.analyzing) return;
    const t = UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English;
    if (!window.confirm(t.logoutConfirmMsg)) return;

    console.trace('[NagrikAI DEBUG] onLogout was called');
    cleanupVoiceAssistant();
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
      selectedState: '',
      selectedFile: null,
      filePreviewUrl: '',
      activeAnalysis: null,
      historyViewing: null,
      authPendingEmail: '',
      authResetRequested: false,
    });
  },
};

function renderApp() {
  if (!appRoot) return;
  const st = getState();
  console.log('[NagrikAI DEBUG] App state:', {
   view: st.view,
   hasUser: Boolean(st.user),
   hasToken: Boolean(getAuthToken()),
   activeTab: st.activeTab
  });

  if (st.user && st.view === 'dashboard') {
    renderDashboard(appRoot, handlers);
    return;
  }

  if (st.view === 'login' || st.view === 'signup' || st.view === 'reset-password') {
    renderAuthPages(appRoot, handlers);
    return;
  }

  renderLandingPage(appRoot, handlers);
}

subscribe(renderApp);

// Bootstrap initial view and fetch public verified portals preview
renderApp();
void loadLandingPortals();

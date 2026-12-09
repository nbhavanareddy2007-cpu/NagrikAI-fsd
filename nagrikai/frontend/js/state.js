/**
 * Centralized reactive application state.
 * The JWT lives in sessionStorage: it survives a page refresh but is cleared
 * when the tab closes (never localStorage, so it doesn't persist across sessions).
 */

const TOKEN_KEY = 'nagrikai_token';

function readStoredToken() {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null; // storage blocked (e.g. some private modes): stay in memory only
  }
}

let authToken = readStoredToken();

export function setAuthToken(token) {
  authToken = token || null;
  try {
    if (authToken) sessionStorage.setItem(TOKEN_KEY, authToken);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    // storage blocked: the token still works for this page load
  }
}

export function getAuthToken() {
  return authToken;
}

const state = {
  // Navigation & Auth
  view: 'landing', // 'landing' | 'login' | 'signup' | 'verify-email' | 'reset-password' | 'dashboard'
  language: 'English',
  user: null,

  // Landing Portals preview
  landingPortalStateFilter: 'Karnataka',
  landingPortals: [],
  landingPortalsLoading: false,

  // Auth form transient status
  authLoading: false,
  authError: '',
  authInfo: '',
  authPendingEmail: '',
  authResetRequested: false,

  // Dashboard active tab
  activeTab: 'overview', // 'overview' | 'analyze' | 'reminders' | 'history' | 'portals' | 'profile'

  // Workspace data
  analyses: [],
  reminders: [],
  notificationLogs: [],
  notifications: [],
  notificationUnreadCount: 0, // all unread for the user (the list holds only the newest 50)
  notificationsLoading: false,
  notificationError: '',
  workspaceError: '',
  portals: [],
  portalError: '',
  systemStatus: null,

  // Analyze tab state
  selectedState: '',
  selectedFile: null,
  filePreviewUrl: '',
  isDragging: false,
  analyzing: false,
  currentStageIdx: 0,
  analyzeError: '',
  pdfPasswordPrompt: '', // '' | 'required' | 'incorrect'
  activeAnalysis: null,
  translatingResult: false,
  autoPlayVoice: false,

  // History tab state
  historyViewing: null,
  historyAutoPlay: false,

  // Reminders tab state
  reminderTab: 'upcoming', // 'upcoming' | 'completed'
  showCreateReminder: false,
  editingReminderId: null,
  remMsg: '',
  remErr: '',

  // Portals directory filter
  portalStateFilter: 'All',
  portalQuery: '',

  // Profile feedback
  profMsg: '',
  profErr: '',
  pwdMsg: '',
  pwdErr: '',
  notificationPrefMsg: '',
  notificationPrefErr: '',
};

const listeners = new Set();

export function getState() {
  return state;
}

export function setState(patch, notify = true) {
  Object.assign(state, patch);
  if (notify) {
    for (const fn of listeners) {
      fn(state);
    }
  }
}

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

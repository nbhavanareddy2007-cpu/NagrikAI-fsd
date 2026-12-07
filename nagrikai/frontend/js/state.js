/**
 * Centralized reactive application state.
 * Security note: JWT token is kept strictly in memory (never localStorage/sessionStorage).
 */

let authToken = null;

export function setAuthToken(token) {
  authToken = token || null;
}

export function getAuthToken() {
  return authToken;
}

const state = {
  // Navigation & Auth
  view: 'landing', // 'landing' | 'login' | 'signup' | 'reset-password' | 'dashboard'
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
  notificationError: '',
  portals: [],
  systemStatus: null,

  // Analyze tab state
  selectedState: '',
  selectedFile: null,
  filePreviewUrl: '',
  isDragging: false,
  analyzing: false,
  currentStageIdx: 0,
  analyzeError: '',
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

import { SUPPORTED_LANGUAGES, SUPPORTED_STATES, UI_TRANSLATIONS } from '../i18n.js';
import { api, ApiError } from '../api.js';
import { disableBrowserPush, enableBrowserPush } from '../browserPush.js';
import { getState, setAuthToken, setState } from '../state.js';
import { escapeHtml, iconSvg, safeUrl } from '../utils/dom.js';
import { renderAnalysisResult } from './analysisResult.js';
import { readChannelChoices, renderChannelChoices } from './reminderChannels.js';
import {
  allowVoiceAutoPlayAgain,
  prepareVoiceForLanguageSwitch,
  settleVoiceLanguageSwitch,
  stopVoiceAssistantSpeech,
} from './voiceAssistant.js';

let analysisRequestInFlight = false;
let workspaceRefreshInFlight = false;
let workspaceRefreshQueued = false;
let portalSearchTimer = null;
let portalRequestSeq = 0;
let reminderRequestInFlight = false;
let translationSeq = 0;
// Password of the selected PDF: memory only, sent with each analysis of that file
// (including a state-mismatch re-run) and forgotten when the file changes.
let pdfPassword = '';
let pdfPasswordDraft = '';
const SUPPORTED_MIME_TYPES = ['application/pdf', 'image/jpeg', 'image/jpg', 'image/png'];
// Backend error codes with a translated message of their own.
const ANALYZE_ERROR_MESSAGE_KEYS = {
  pdf_damaged: 'pdfDamagedErr',
  file_damaged: 'fileDamagedErr',
  pdf_xfa_form: 'pdfXfaErr',
  ai_busy: 'aiBusyErr',
  ai_quota_exceeded: 'aiQuotaErr',
  ai_key_invalid: 'aiKeyInvalidErr',
  ai_permission_denied: 'aiPermissionErr',
  ai_model_unavailable: 'aiModelUnavailableErr',
  ai_not_configured: 'aiNotConfiguredErr',
  ai_language_failed: 'aiLanguageFailedErr',
};

/** The translated message for a backend error code, else the server's own message. */
function errorMessageFor(err, t) {
  const key = err instanceof ApiError ? ANALYZE_ERROR_MESSAGE_KEYS[err.code] : '';
  return (key && t[key]) || err?.message || t.errorGeneric;
}

function hasExtension(file, extensions) {
  const name = String(file?.name || '').toLowerCase();
  return extensions.some((ext) => name.endsWith(ext));
}

function isPdfFile(file) {
  return Boolean(file) && (file.type === 'application/pdf' || hasExtension(file, ['.pdf']));
}

function isImageFile(file) {
  return (
    Boolean(file) &&
    (String(file.type).startsWith('image/') || hasExtension(file, ['.jpg', '.jpeg', '.png']))
  );
}

function isSupportedUpload(file) {
  if (SUPPORTED_MIME_TYPES.includes(file.type)) return true;
  // Files saved from email or WhatsApp often arrive with no type or a generic one.
  // Go by the extension; the server checks the real content.
  const genericType = !file.type || file.type === 'application/octet-stream';
  return genericType && hasExtension(file, ['.pdf', '.jpg', '.jpeg', '.png']);
}

function forgetPdfPassword() {
  pdfPassword = '';
  pdfPasswordDraft = '';
}
const DEFAULT_NOTIFICATION_PREFERENCES = {
  in_app: true,
  email: true,
  browser_push: false,
};
// No default deadline: "today" + "1 day before" is a time that has already passed.
let reminderFormDraft = {
  title: '',
  document_label: '',
  deadline_date: '',
  offset_type: 'one_day_before',
  custom_datetime: '',
  notes: '',
  channels: null, // null: the account's notification preferences
};

/** Today's date in the browser's own timezone (toISOString() would give the UTC date). */
function localDateString(date = new Date()) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function reminderDateTimeInput(isoDateTime) {
  const date = new Date(isoDateTime);
  if (Number.isNaN(date.getTime())) return '';
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date);
  const values = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  return `${values.year}-${values.month}-${values.day}T${values.hour}:${values.minute}`;
}

// New in-app notifications are created by the server's scheduler, so the page asks for
// them: when the Notifications page opens, when the tab becomes visible, and every minute.
const NOTIFICATION_POLL_MS = 60 * 1000;
let notificationPollTimer = null;
let notificationRequestSeq = 0;

function notificationSignature(items) {
  return JSON.stringify((items || []).map((n) => [n.id, n.read_at]));
}

export async function refreshNotifications({ showLoading = false } = {}) {
  if (!getState().user) return;
  const seq = ++notificationRequestSeq;
  if (showLoading) setState({ notificationsLoading: true, notificationError: '' });
  try {
    const res = await api.listNotifications();
    if (seq !== notificationRequestSeq || !getState().user) return;
    const st = getState();
    const items = Array.isArray(res.notifications) ? res.notifications : [];
    const unread = Number(res.unread_count) || 0;
    const changed =
      unread !== st.notificationUnreadCount ||
      notificationSignature(items) !== notificationSignature(st.notifications);
    // Re-render only when something changed, so polling never disturbs a form being typed.
    if (changed || st.notificationsLoading || st.notificationError) {
      setState({
        notifications: items,
        notificationUnreadCount: unread,
        notificationsLoading: false,
        notificationError: '',
      });
    }
  } catch (err) {
    if (seq !== notificationRequestSeq || !getState().user) return;
    const st = getState();
    const t = UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English;
    const message = err.message || t.errorGeneric;
    if (st.notificationsLoading || st.notificationError !== message) {
      setState({ notificationsLoading: false, notificationError: message });
    }
  }
}

function refreshWhenVisible() {
  if (document.visibilityState === 'visible') void refreshNotifications();
}

export function startNotificationPolling() {
  if (notificationPollTimer) return;
  notificationPollTimer = setInterval(refreshWhenVisible, NOTIFICATION_POLL_MS);
  document.addEventListener('visibilitychange', refreshWhenVisible);
}

export function stopNotificationPolling() {
  clearInterval(notificationPollTimer);
  notificationPollTimer = null;
  document.removeEventListener('visibilitychange', refreshWhenVisible);
  notificationRequestSeq += 1; // ignore replies that arrive after logout
}

const DELIVERY_TONES = {
  sent: 'bg-[#0A5C44]/12 text-[#0A5C44]',
  failed: 'bg-[#F25438]/12 text-[#B32E17]',
  partial: 'bg-[#FFD233]/40 text-[#152922]',
};

/** "Reminder sent" plus how each chosen channel was delivered (from the server's log). */
function renderReminderDelivery(reminder, t) {
  const delivery = reminder.delivery || {};
  const names = {
    in_app: t.inAppNotificationsLabel,
    email: t.emailNotificationsLabel,
    browser_push: t.browserPushNotificationsLabel,
  };
  const chips = Object.entries(delivery)
    .filter(([, result]) => result && result.status && !String(result.status).startsWith('disabled'))
    .map(([channel, result]) => {
      const tone = DELIVERY_TONES[result.status] || 'bg-[#F4EDD8] text-[#4B6159]';
      return `<span class="inline-flex rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${tone}">${escapeHtml(names[channel] || channel)}: ${escapeHtml(String(result.status).replace(/_/g, ' '))}</span>`;
    })
    .join('');
  if (!chips && !reminder.notified_at) return '';
  return `
    <div class="flex flex-wrap items-center gap-1.5 pt-1.5">
      ${reminder.notified_at ? `<span class="inline-flex rounded-full bg-[#0A5C44] text-white px-2.5 py-0.5 text-[11px] font-semibold">${escapeHtml(t.reminderSentBadge)}</span>` : ''}
      ${chips ? `<span class="text-[11px] text-[#4B6159]">${escapeHtml(t.deliveryLabel)}:</span>${chips}` : ''}
    </div>`;
}

/** The account's notification preferences, used as defaults for a new reminder. */
function accountChannels(user) {
  return { ...DEFAULT_NOTIFICATION_PREFERENCES, ...(user?.notification_preferences || {}) };
}

export async function refreshWorkspaceData() {
  if (workspaceRefreshInFlight) {
    workspaceRefreshQueued = true;
    return;
  }

  workspaceRefreshInFlight = true;
  try {
    do {
      workspaceRefreshQueued = false;
      try {
        const [aRes, rRes, sRes, nRes] = await Promise.all([
          api.listAnalyses(),
          api.listReminders(),
          api.getSystemStatus(),
          api.listNotifications(),
        ]);
        setState({
          analyses: aRes.analyses || [],
          reminders: rRes.reminders || [],
          notificationLogs: rRes.notification_logs || [],
          notifications: nRes.notifications || [],
          notificationUnreadCount: Number(nRes.unread_count) || 0,
          systemStatus: sRes || null,
          workspaceError: '',
        });
      } catch (err) {
        // An expired login is handled globally (back to the login page); show anything else.
        if (getState().user) {
          const t = UI_TRANSLATIONS[getState().language] || UI_TRANSLATIONS.English;
          setState({ workspaceError: `${t.refreshErrorMsg} (${err.message || t.errorGeneric})` });
        }
      }
    } while (workspaceRefreshQueued);
  } finally {
    workspaceRefreshInFlight = false;
  }
}

export async function loadDirectoryPortals() {
  const st = getState();
  const filter =
    st.portalStateFilter === 'Central Government / Not Sure'
      ? 'Central Government'
      : st.portalStateFilter;
  const seq = ++portalRequestSeq;
  try {
    const res = await api.listOfficialSources(filter, st.portalQuery);
    if (seq !== portalRequestSeq) return; // a newer search already started; drop this reply
    setState({ portals: res.sources || [], portalError: '' }, false);
    const grid = document.getElementById('portals-results-grid');
    if (grid) {
      paintPortalsGrid(
        grid,
        res.sources || [],
        UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English
      );
    }
  } catch {
    if (seq !== portalRequestSeq) return;
    const t = UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English;
    setState({ portals: [], portalError: t.refreshErrorMsg }, false);
    const grid = document.getElementById('portals-results-grid');
    if (grid) paintPortalsGrid(grid, [], t, t.refreshErrorMsg);
  }
}

function paintPortalsGrid(grid, portals, t, errorMessage = '') {
  if (!grid) return;
  if (errorMessage) {
    grid.innerHTML = `
      <div role="alert" class="col-span-full rounded-3xl bg-white border border-[#F25438]/30 p-8 text-center text-sm text-[#F25438]">
        ${escapeHtml(errorMessage)}
      </div>
    `;
    return;
  }
  if (!portals.length) {
    grid.innerHTML = `
      <div class="col-span-full rounded-3xl bg-white border border-[#152922]/12 p-8 text-center text-sm text-[#4B6159]">
        No matching verified official portals found.
      </div>
    `;
    return;
  }
  grid.innerHTML = portals
    .map(
      (p) => `
    <div class="rounded-3xl bg-white border border-[#152922]/12 p-5 flex flex-col justify-between gap-3">
      <div class="space-y-1">
        <p class="text-xs font-semibold text-[#0A5C44]">
          ${escapeHtml(p.state)} · ${escapeHtml(p.source_type)}
        </p>
        <h3 class="font-display text-base font-bold">${escapeHtml(p.website_name)}</h3>
        <p class="text-xs text-[#4B6159]">${escapeHtml(p.department_name)}</p>
        <p class="text-xs text-[#152922] pt-1">${escapeHtml(p.service_description)}</p>
        <p class="text-xs text-[#4B6159] pt-1">
          <strong>${escapeHtml(t.verifyLabel)}:</strong> ${escapeHtml(p.verification_instructions)}
        </p>
      </div>
      <div class="pt-3 border-t border-[#152922]/10 flex items-center justify-between gap-2">
        <span class="text-xs font-mono-tabular text-[#0A5C44] truncate">${escapeHtml(p.verified_url)}</span>
        <a
          href="${safeUrl(p.verified_url)}"
          target="_blank"
          rel="noopener noreferrer"
          class="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-full bg-[#F25438] text-white text-xs font-semibold whitespace-nowrap shrink-0"
        >
          ${escapeHtml(t.visitBtn)}
          ${iconSvg('external-link', 'w-3 h-3')}
        </a>
      </div>
    </div>
  `
    )
    .join('');
}

function needsTranslation(target, nextLang) {
  return Boolean(target && target.analysis_id && target.language !== nextLang);
}

async function translateRecord(target, nextLang, targetKey, seq) {
  const res = await api.translateAnalysis(target.analysis_id, nextLang);
  if (seq !== translationSeq) return; // the user picked another language meanwhile
  const merged = {
    ...res.analysis,
    auto_created_reminders: target.auto_created_reminders,
  };
  const nextAnalyses = (getState().analyses || []).map((a) =>
    a.analysis_id === merged.analysis_id ? merged : a
  );
  setState({ [targetKey]: merged, analyses: nextAnalyses });
}

async function handleGlobalLanguageSwitch(nextLang, handlers) {
  // Quick switches overlap; only the latest one may apply its results.
  const seq = ++translationSeq;
  // Silence the old language before anything re-renders; reading continues from the
  // same section once the explanation is shown in the new language.
  prepareVoiceForLanguageSwitch(nextLang);
  handlers.onChangeLanguage(nextLang);
  try {
    const res = await api.updateLanguage(nextLang);
    if (res && res.user) {
      setState({ user: res.user }, false);
    }
  } catch {
    // keep client preference active even on transient network blip
  }
  if (seq !== translationSeq) return;

  const st = getState();
  const jobs = [];
  if (!st.activeAnalysis?.state_mismatch && needsTranslation(st.activeAnalysis, nextLang)) {
    jobs.push(translateRecord(st.activeAnalysis, nextLang, 'activeAnalysis', seq));
  }
  if (needsTranslation(st.historyViewing, nextLang)) {
    jobs.push(translateRecord(st.historyViewing, nextLang, 'historyViewing', seq));
  }
  // Also clears a spinner left by an older switch whose result is now ignored.
  if (st.translatingResult !== jobs.length > 0) {
    setState({ translatingResult: jobs.length > 0 });
  }
  if (!jobs.length) {
    settleVoiceLanguageSwitch(); // nothing to translate: continue now, or stop if impossible
    return;
  }

  const results = await Promise.allSettled(jobs);
  if (seq !== translationSeq) return;
  const failed = results.find((r) => r.status === 'rejected');
  const t = UI_TRANSLATIONS[getState().language] || UI_TRANSLATIONS.English;
  setState({
    translatingResult: false,
    ...(failed ? { analyzeError: errorMessageFor(failed.reason, t) } : {}),
  });
  // A failed translation must not let the old language resume.
  settleVoiceLanguageSwitch();
}

function handleFileChosen(file) {
  const st = getState();
  const t = UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English;

  if (!file) {
    if (st.filePreviewUrl) URL.revokeObjectURL(st.filePreviewUrl);
    forgetPdfPassword();
    setState({
      selectedFile: null,
      filePreviewUrl: '',
      activeAnalysis: null,
      analyzeError: '',
      pdfPasswordPrompt: '',
    });
    return;
  }

  if (!isSupportedUpload(file)) {
    setState({ analyzeError: t.unsupportedFileErr, activeAnalysis: null });
    return;
  }
  if (file.size > 12 * 1024 * 1024) {
    setState({ analyzeError: t.fileTooLargeErr, activeAnalysis: null });
    return;
  }

  if (st.filePreviewUrl) URL.revokeObjectURL(st.filePreviewUrl);
  forgetPdfPassword();
  setState({
    selectedFile: file,
    filePreviewUrl: URL.createObjectURL(file),
    activeAnalysis: null,
    analyzeError: '',
    pdfPasswordPrompt: '',
  });
}

async function runDocumentAnalysis(confirmDetectedState = false, overrideState = '') {
  const st = getState();
  const t = UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English;
  const stateToUse = overrideState || st.selectedState;

  if (analysisRequestInFlight || st.analyzing) return;

  if (!stateToUse) {
    setState({ analyzeError: t.selectStatePrompt });
    return;
  }
  if (!st.selectedFile) {
    setState({ analyzeError: t.selectFileErr });
    return;
  }

  stopVoiceAssistantSpeech();
  analysisRequestInFlight = true;

  let stageTimer = null;
  try {
    setState({
      analyzing: true,
      analyzeError: '',
      pdfPasswordPrompt: '',
      autoPlayVoice: false,
      currentStageIdx: 0,
    });

    stageTimer = setInterval(() => {
      const curr = getState().currentStageIdx;
      if (curr < 6) {
        setState({ currentStageIdx: curr + 1 });
      }
    }, 950);

    const res = await api.analyzeDocument({
      file: st.selectedFile,
      selected_state: stateToUse,
      language: getState().language,
      confirm_detected_state: confirmDetectedState,
      pdf_password: pdfPassword,
    });
    if (!res || !res.analysis) {
      throw new Error(t.errorGeneric);
    }
    const analysis = res.analysis;
    // Every new result is read aloud, even one that reuses a key (unsaved results have no id).
    allowVoiceAutoPlayAgain();
    setState({
      currentStageIdx: 7,
      analyzing: false,
      activeAnalysis: analysis,
      autoPlayVoice: true,
    });
    void refreshWorkspaceData();
  } catch (err) {
    const code = err instanceof ApiError ? err.code : '';
    if (code === 'pdf_password_required' || code === 'pdf_password_incorrect') {
      pdfPassword = '';
      setState({
        analyzing: false,
        analyzeError: '',
        pdfPasswordPrompt: code === 'pdf_password_incorrect' ? 'incorrect' : 'required',
      });
    } else {
      setState({
        analyzing: false,
        analyzeError: errorMessageFor(err, t),
      });
    }
  } finally {
    if (stageTimer) clearInterval(stageTimer);
    analysisRequestInFlight = false;
  }
}

export function renderDashboard(container, handlers) {
  const st = getState();
  const t = UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English;
  const user = st.user;
  if (!user) return;
  const unreadNotificationCount = Number(st.notificationUnreadCount) || 0;

  const navItems = [
    { key: 'overview', label: t.navOverview, icon: 'layout-dashboard' },
    { key: 'analyze', label: t.navAnalyze, icon: 'file-text' },
    { key: 'reminders', label: t.navReminders, icon: 'bell' },
    {
      key: 'notifications',
      label: `${t.navNotifications}${unreadNotificationCount ? ` (${unreadNotificationCount})` : ''}`,
      icon: 'bell',
    },
    { key: 'history', label: t.navHistory, icon: 'history' },
    { key: 'portals', label: t.navPortalsDir, icon: 'shield-check' },
    { key: 'profile', label: t.navProfile, icon: 'user' },
  ];

  const upcomingReminders = (st.reminders || []).filter((r) => r.status === 'upcoming');
  const completedReminders = (st.reminders || []).filter((r) => r.status === 'completed');

  container.innerHTML = `
    <div class="min-h-screen bg-[#FBF6E6] text-[#152922] flex flex-col lg:flex-row">
      <!-- Forest Green Sidebar -->
      <aside class="lg:w-64 bg-[#0A5C44] text-white flex flex-col justify-between p-5 shrink-0">
        <div class="space-y-6">
          <div class="flex items-center justify-between lg:justify-start gap-2.5 px-2">
            <div class="flex items-center gap-2.5">
              <span class="w-8 h-8 rounded-lg bg-[#FFD233] text-[#152922] font-display font-black flex items-center justify-center text-sm">
                N
              </span>
              <span class="font-display text-xl font-extrabold">${escapeHtml(t.brandName)}</span>
            </div>
          </div>

          <nav class="flex lg:flex-col gap-1.5 overflow-x-auto pb-1 lg:pb-0">
            ${navItems
              .map((item) => {
                const active = st.activeTab === item.key;
                return `
                <button
                  type="button"
                  data-nav-tab="${escapeHtml(item.key)}"
                  class="flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-semibold transition-colors whitespace-nowrap shrink-0 ${
                    active
                      ? 'bg-[#FFD233] text-[#152922]'
                      : 'text-[#DCEFE6] hover:bg-white/10 hover:text-white'
                  }"
                >
                  ${iconSvg(item.icon, 'w-4 h-4 shrink-0')}
                  <span>${escapeHtml(item.label)}</span>
                </button>
              `;
              })
              .join('')}
          </nav>
        </div>

        <div class="hidden lg:block pt-6 border-t border-white/15 space-y-3">
          <div class="px-2">
            <p class="text-xs font-semibold text-white truncate">${escapeHtml(user.full_name)}</p>
            <p class="text-[11px] text-[#C8E3D6] truncate">${escapeHtml(user.email)}</p>
          </div>
          <button
            type="button"
            data-action="logout"
            ${st.analyzing ? 'disabled' : ''}
            class="w-full flex items-center gap-2 px-3.5 py-2 rounded-xl bg-white/10 hover:bg-[#F25438] text-white text-xs font-semibold transition-colors"
          >
            ${iconSvg('log-out', 'w-4 h-4')}
            <span>${escapeHtml(t.logoutBtn)}</span>
          </button>
        </div>
      </aside>

      <!-- Main Workspace -->
      <div class="flex-1 flex flex-col min-w-0">
        <header class="bg-white border-b border-[#152922]/10 px-6 py-4 flex flex-wrap items-center justify-between gap-4">
          <div class="text-sm font-semibold text-[#152922]">
            ${escapeHtml((navItems.find((n) => n.key === st.activeTab) || navItems[0]).label)}
          </div>

          <div class="flex items-center gap-3">
            <div class="flex items-center gap-1.5">
              ${iconSvg('globe', 'w-4 h-4 text-[#0A5C44]')}
              <select
                id="dash-global-lang"
                aria-label="${escapeHtml(t.outputLanguageLabel)}"
                class="rounded-xl border border-[#152922]/15 bg-[#FBF6E6] px-3 py-1.5 text-xs font-semibold text-[#152922]"
              >
                ${SUPPORTED_LANGUAGES.map(
                  (lang) => `
                  <option value="${escapeHtml(lang)}" ${st.language === lang ? 'selected' : ''}>
                    ${escapeHtml(t.languageNames[lang])}
                  </option>
                `
                ).join('')}
              </select>
            </div>

            <button
              type="button"
              data-action="logout"
              ${st.analyzing ? 'disabled' : ''}
              class="lg:hidden inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-[#F25438] text-white text-xs font-semibold"
            >
              ${iconSvg('log-out', 'w-3.5 h-3.5')}
              ${escapeHtml(t.logoutBtn)}
            </button>
          </div>
        </header>

        <main class="flex-1 p-5 sm:p-8 max-w-6xl w-full mx-auto space-y-6">
          ${
            st.workspaceError
              ? `<div role="alert" class="rounded-2xl bg-[#F25438]/10 text-[#F25438] px-4 py-3 text-sm font-semibold">
                  ${escapeHtml(st.workspaceError)}
                </div>`
              : ''
          }
          ${renderTabBody(st, t, user, upcomingReminders, completedReminders)}
        </main>
      </div>
    </div>
  `;

  // Wire Sidebar & Header controls
  container.querySelectorAll('[data-nav-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const tab = btn.dataset.navTab;
      if (tab !== st.activeTab) {
        stopVoiceAssistantSpeech();
      }
      setState({ activeTab: tab });
      if (tab === 'portals' && (!st.portals || st.portals.length === 0)) {
        void loadDirectoryPortals();
      }
      if (tab === 'notifications') {
        void refreshNotifications({ showLoading: true });
      }
    });
  });

  container.querySelectorAll('[data-action="logout"]').forEach((btn) => {
    btn.addEventListener('click', () => {
      stopVoiceAssistantSpeech();
      handlers.onLogout();
    });
  });

  container.querySelector('#dash-global-lang')?.addEventListener('change', (e) => {
    void handleGlobalLanguageSwitch(e.target.value, handlers);
  });

  // Tab-specific event wiring
  wireTabEvents(container, st, t, user, handlers);
}

function renderTabBody(st, t, user, upcomingReminders, completedReminders) {
  if (st.activeTab === 'overview') {
    return `
      <div class="space-y-6">
        <div class="rounded-3xl bg-[#0A5C44] text-white p-7 sm:p-9 flex flex-col md:flex-row md:items-center md:justify-between gap-6">
          <div class="space-y-2">
            <p class="text-xs font-semibold text-[#FFD233]">
              ${escapeHtml(t.outputLanguageLabel)}: ${escapeHtml(t.languageNames[st.language] || st.language)} ·
              ${escapeHtml(t.stateNames[user.preferred_state] || user.preferred_state)}
            </p>
            <h1 class="font-display text-2xl sm:text-3xl font-extrabold">
              ${escapeHtml(t.welcomeBack)}, ${escapeHtml(user.full_name)}
            </h1>
            <p class="text-sm text-[#D7ECE2] max-w-xl">${escapeHtml(t.overviewWelcomeDesc)}</p>
          </div>
          <button
            type="button"
            id="ov-quick-analyze"
            class="inline-flex items-center gap-2 px-6 py-3 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white text-sm font-bold transition-colors whitespace-nowrap shrink-0"
          >
            ${escapeHtml(t.quickAnalyzeBtn)}
            ${iconSvg('arrow-right', 'w-4 h-4')}
          </button>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-4">
            <div class="flex items-center justify-between">
              <h2 class="font-display text-lg font-bold">${escapeHtml(t.upcomingRemindersTitle)}</h2>
              <button type="button" id="ov-manage-reminders" class="text-xs font-bold text-[#F25438] hover:underline">
                ${escapeHtml(t.manageAllBtn)}
              </button>
            </div>
            ${
              upcomingReminders.length === 0
                ? `<p class="text-sm text-[#4B6159]">${escapeHtml(t.noRemindersYet)}</p>`
                : `<div class="space-y-3">
                    ${upcomingReminders
                      .slice(0, 4)
                      .map(
                        (r) => `
                      <div class="rounded-2xl bg-[#FBF6E6] p-4 flex items-center justify-between gap-3">
                        <div>
                          <p class="text-sm font-bold text-[#152922]">${escapeHtml(r.title)}</p>
                          <p class="text-xs text-[#4B6159]">
                            ${escapeHtml(r.document_label)} · ${escapeHtml(t.dueLabel)}
                            <span class="font-mono-tabular font-semibold">${escapeHtml(r.deadline_date)}</span>
                          </p>
                        </div>
                        <span class="text-xs font-semibold text-[#0A5C44] whitespace-nowrap">IST</span>
                      </div>
                    `
                      )
                      .join('')}
                  </div>`
            }
          </section>

          <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-4">
            <div class="flex items-center justify-between">
              <h2 class="font-display text-lg font-bold">${escapeHtml(t.recentAnalysesTitle)}</h2>
              <button type="button" id="ov-view-history" class="text-xs font-bold text-[#F25438] hover:underline">
                ${escapeHtml(t.viewHistoryBtn)}
              </button>
            </div>
            ${
              st.analyses.length === 0
                ? `<p class="text-sm text-[#4B6159]">${escapeHtml(t.noHistoryYet)}</p>`
                : `<div class="space-y-3">
                    ${st.analyses
                      .slice(0, 4)
                      .map(
                        (a) => `
                      <button
                        type="button"
                        data-ov-analysis-id="${escapeHtml(a.analysis_id)}"
                        class="w-full text-left rounded-2xl bg-[#FBF6E6] hover:bg-[#F4EDD8] p-4 transition-colors flex items-center justify-between gap-3"
                      >
                        <div>
                          <p class="text-sm font-bold text-[#152922]">
                            ${escapeHtml(a.document_label || a.document_type)}
                          </p>
                          <p class="text-xs text-[#4B6159]">
                            ${escapeHtml(a.document_category || a.classification)} ·
                            ${escapeHtml(t.stateNames[a.selected_state] || a.selected_state)} ·
                            ${escapeHtml(t.languageNames[a.language] || a.language)}
                          </p>
                        </div>
                        ${iconSvg('arrow-right', 'w-4 h-4 text-[#0A5C44] shrink-0')}
                      </button>
                    `
                      )
                      .join('')}
                  </div>`
            }
          </section>
        </div>
      </div>
    `;
  }

  if (st.activeTab === 'analyze') {
    return `
      <div class="space-y-6">
        <!-- Step 1: Mandatory Jurisdiction Selection -->
        <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 sm:p-8 space-y-4">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div class="flex items-center gap-2 text-xs font-bold text-[#0A5C44]">
                ${iconSvg('map-pin', 'w-4 h-4')}
                <span>${escapeHtml(t.step1Badge)}</span>
              </div>
              <h2 class="font-display text-xl sm:text-2xl font-extrabold mt-1">
                ${escapeHtml(t.selectStatePrompt)}
              </h2>
              <p class="text-xs sm:text-sm text-[#4B6159] mt-0.5">${escapeHtml(t.selectStateHelper)}</p>
            </div>

            ${
              st.selectedState
                ? `<button type="button" id="an-change-state" class="text-xs font-bold text-[#F25438] hover:underline">
                    ${escapeHtml(t.changeStateBtn)}
                  </button>`
                : ''
            }
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            ${SUPPORTED_STATES.map((stateOpt) => {
              const isSelected = st.selectedState === stateOpt;
              return `
                <button
                  type="button"
                  data-select-state="${escapeHtml(stateOpt)}"
                  class="p-3.5 rounded-2xl text-left text-sm font-semibold border transition-colors ${
                    isSelected
                      ? 'bg-[#0A5C44] text-white border-[#0A5C44]'
                      : 'bg-[#FBF6E6] text-[#152922] border-[#152922]/15 hover:border-[#0A5C44]'
                  }"
                >
                  ${escapeHtml(t.stateNames[stateOpt])}
                </button>
              `;
            }).join('')}
          </div>
        </section>

        <!-- Step 2: Upload Interface (Shown ONLY after State is selected) -->
        ${
          st.selectedState
            ? `
          <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 sm:p-8 space-y-5">
            <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
              <div>
                <p class="text-xs font-bold text-[#0A5C44]">
                  ${escapeHtml(t.step2Prefix)} ${escapeHtml(t.stateNames[st.selectedState] || st.selectedState)}
                </p>
                <h3 class="font-display text-xl font-bold">${escapeHtml(t.uploadTitle)}</h3>
              </div>

              <div class="flex items-center gap-2">
                <label class="text-xs font-medium text-[#4B6159]">${escapeHtml(t.outputLanguageLabel)}:</label>
                <select
                  id="an-output-lang"
                  class="rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3 py-1.5 text-xs font-semibold"
                >
                  ${SUPPORTED_LANGUAGES.map(
                    (lang) => `
                    <option value="${escapeHtml(lang)}" ${st.language === lang ? 'selected' : ''}>
                      ${escapeHtml(t.languageNames[lang])}
                    </option>
                  `
                  ).join('')}
                </select>
              </div>
            </div>

            ${
              !st.selectedFile
                ? `
              <div
                id="an-dropzone"
                class="rounded-3xl border-2 border-dashed p-10 text-center space-y-4 transition-colors ${
                  st.isDragging
                    ? 'border-[#F25438] bg-[#F25438]/5'
                    : 'border-[#152922]/20 bg-[#FBF6E6]/60'
                }"
              >
                <div class="w-12 h-12 rounded-2xl bg-[#0A5C44] text-white flex items-center justify-center mx-auto">
                  ${iconSvg('upload', 'w-6 h-6')}
                </div>
                <div class="space-y-1">
                  <p class="text-sm font-semibold text-[#152922]">${escapeHtml(t.uploadSubtitle)}</p>
                  <p class="text-xs text-[#4B6159]">${escapeHtml(t.uploadAcceptedHint)}</p>
                </div>
                <input
                  id="an-file-input"
                  type="file"
                  accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
                  class="hidden"
                />
                <button
                  type="button"
                  id="an-browse-btn"
                  class="px-6 py-2.5 rounded-full bg-[#0A5C44] hover:bg-[#074734] text-white text-sm font-semibold transition-colors"
                >
                  ${escapeHtml(t.browseFilesBtn)}
                </button>
              </div>
            `
                : `
              <div class="rounded-3xl bg-[#FBF6E6] p-5 space-y-4">
                <div class="flex flex-wrap items-center justify-between gap-3">
                  <div class="flex items-center gap-3">
                    <div class="w-10 h-10 rounded-xl bg-[#0A5C44] text-white flex items-center justify-center">
                      ${iconSvg('file-check', 'w-5 h-5')}
                    </div>
                    <div>
                      <p class="text-sm font-bold text-[#152922]">${escapeHtml(st.selectedFile.name)}</p>
                      <p class="text-xs text-[#4B6159] font-mono-tabular">
                        ${(st.selectedFile.size / 1024).toFixed(1)} KB · ${escapeHtml(st.selectedFile.type)}
                      </p>
                    </div>
                  </div>

                  <div class="flex items-center gap-2">
                    <button
                      type="button"
                      id="an-remove-file"
                      ${st.analyzing ? 'disabled' : ''}
                      class="inline-flex items-center gap-1.5 px-4 py-2 rounded-full border border-[#152922]/20 bg-white text-xs font-semibold text-[#152922] hover:bg-[#F4EDD8]"
                    >
                      ${iconSvg('x', 'w-3.5 h-3.5')}
                      ${escapeHtml(t.removeReuploadBtn)}
                    </button>

                    <button
                      type="button"
                      id="an-submit-btn"
                      ${st.analyzing ? 'disabled' : ''}
                      class="inline-flex items-center gap-2 px-6 py-2.5 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white text-sm font-bold transition-colors disabled:opacity-50"
                    >
                      ${escapeHtml(st.analyzing ? t.analyzingBtn : t.analyzeDocBtn)}
                    </button>
                  </div>
                </div>

                ${
                  isImageFile(st.selectedFile) && st.filePreviewUrl
                    ? `<div class="rounded-2xl overflow-hidden border border-[#152922]/15 bg-white max-h-72 flex items-center justify-center">
                        <img src="${escapeHtml(st.filePreviewUrl)}" alt="${escapeHtml(st.selectedFile.name)}" class="max-h-72 object-contain" />
                      </div>`
                    : isPdfFile(st.selectedFile) && st.filePreviewUrl
                      ? `<div class="rounded-2xl overflow-hidden border border-[#152922]/15 bg-white">
                          <iframe src="${escapeHtml(st.filePreviewUrl)}" title="${escapeHtml(st.selectedFile.name)}" class="w-full h-64"></iframe>
                        </div>`
                      : ''
                }
              </div>
            `
            }

            ${
              st.pdfPasswordPrompt && st.selectedFile && !st.analyzing
                ? `
              <form id="an-pdf-password-form" class="rounded-2xl border border-[#0A5C44]/30 bg-[#FBF6E6] p-5 space-y-3">
                <div class="flex items-start gap-3">
                  ${iconSvg('key-round', 'w-5 h-5 text-[#0A5C44] shrink-0 mt-0.5')}
                  <div class="space-y-1">
                    <p class="text-sm font-bold text-[#152922]">${escapeHtml(t.pdfPasswordTitle)}</p>
                    <p class="text-xs text-[#4B6159]">${escapeHtml(t.pdfPasswordHelp)}</p>
                  </div>
                </div>
                ${
                  st.pdfPasswordPrompt === 'incorrect'
                    ? `<p role="alert" class="text-xs font-semibold text-[#B32E17]">${escapeHtml(t.pdfPasswordIncorrect)}</p>`
                    : ''
                }
                <div class="flex flex-col sm:flex-row gap-2">
                  <input
                    id="an-pdf-password"
                    type="password"
                    required
                    autocomplete="off"
                    aria-label="${escapeHtml(t.pdfPasswordLabel)}"
                    placeholder="${escapeHtml(t.pdfPasswordLabel)}"
                    class="flex-1 rounded-xl border border-[#152922]/20 bg-white px-3.5 py-2 text-sm"
                  />
                  <button
                    type="submit"
                    class="inline-flex items-center justify-center gap-1.5 px-5 py-2 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white text-sm font-bold transition-colors whitespace-nowrap"
                  >
                    ${iconSvg('key-round', 'w-4 h-4')}
                    ${escapeHtml(t.pdfPasswordSubmit)}
                  </button>
                </div>
              </form>
            `
                : ''
            }

            ${
              st.analyzing
                ? `
              <div class="rounded-3xl bg-[#0A5C44] text-white p-6 space-y-4">
                <div class="flex items-center justify-between">
                  <h4 class="font-display text-base font-bold">${escapeHtml(t.processingTitle)}</h4>
                  <span class="text-xs font-mono-tabular text-[#FFD233]">
                    ${escapeHtml(t.stageLabel)} ${st.currentStageIdx + 1} / ${t.processingStages.length}
                  </span>
                </div>
                <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                  ${t.processingStages
                    .map((stage, idx) => {
                      const done = idx < st.currentStageIdx;
                      const active = idx === st.currentStageIdx;
                      return `
                      <div class="rounded-xl px-3 py-2.5 text-xs flex items-center gap-2 ${
                        done
                          ? 'bg-[#FFD233] text-[#152922] font-semibold'
                          : active
                            ? 'bg-white text-[#152922] font-bold'
                            : 'bg-white/10 text-[#C8E3D6]'
                      }">
                        <span class="font-mono-tabular">${idx + 1}.</span>
                        <span>${escapeHtml(stage)}</span>
                      </div>
                    `;
                    })
                    .join('')}
                </div>
              </div>
            `
                : ''
            }

            ${
              st.analyzeError
                ? `<div class="rounded-2xl bg-[#F25438]/12 border border-[#F25438]/30 px-4 py-3 text-sm font-medium text-[#B32E17]">
                    ${escapeHtml(st.analyzeError)}
                  </div>`
                : ''
            }
          </section>
        `
            : ''
        }

        <div id="an-result-slot"></div>
      </div>
    `;
  }

  if (st.activeTab === 'reminders') {
    const shownList = st.reminderTab === 'upcoming' ? upcomingReminders : completedReminders;
    return `
      <div class="space-y-6">
        <div class="flex flex-wrap items-center justify-between gap-4">
          <div class="flex items-center gap-2 bg-white border border-[#152922]/12 rounded-full p-1">
            <button
              type="button"
              data-rem-tab="upcoming"
              class="px-4 py-1.5 rounded-full text-xs font-bold transition-colors ${
                st.reminderTab === 'upcoming'
                  ? 'bg-[#0A5C44] text-white'
                  : 'text-[#4B6159] hover:text-[#152922]'
              }"
            >
              ${escapeHtml(t.upcomingTab)} (${upcomingReminders.length})
            </button>
            <button
              type="button"
              data-rem-tab="completed"
              class="px-4 py-1.5 rounded-full text-xs font-bold transition-colors ${
                st.reminderTab === 'completed'
                  ? 'bg-[#0A5C44] text-white'
                  : 'text-[#4B6159] hover:text-[#152922]'
              }"
            >
              ${escapeHtml(t.completedTab)} (${completedReminders.length})
            </button>
          </div>

          <button
            type="button"
            id="rem-new-btn"
            class="inline-flex items-center gap-1.5 px-5 py-2.5 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white text-sm font-bold transition-colors"
          >
            ${iconSvg('plus', 'w-4 h-4')}
            ${escapeHtml(t.createReminderBtn)}
          </button>
        </div>

        ${
          st.remMsg
            ? `<div class="rounded-2xl bg-[#0A5C44]/10 text-[#0A5C44] px-4 py-3 text-sm font-semibold">
                ${escapeHtml(st.remMsg)}
              </div>`
            : ''
        }
        ${
          st.remErr
            ? `<div role="alert" class="rounded-2xl bg-[#F25438]/10 text-[#F25438] px-4 py-3 text-sm font-semibold">
                ${escapeHtml(st.remErr)}
              </div>`
            : ''
        }

        ${
          st.showCreateReminder
            ? `
          <form id="rem-modal-form" class="rounded-3xl bg-white border border-[#152922]/15 p-6 space-y-4">
            <div class="flex items-center justify-between">
              <h3 class="font-display text-lg font-bold">
                ${escapeHtml(st.editingReminderId ? t.editReminderTitle : t.newReminderTitle)}
              </h3>
              <button type="button" id="rem-close-form" class="text-xs text-[#4B6159]">
                ${escapeHtml(t.closeBtn)}
              </button>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label class="block text-xs font-semibold mb-1">${escapeHtml(t.titleLabel)}</label>
                <input
                  type="text"
                  name="title"
                  required
                  value="${escapeHtml(reminderFormDraft.title)}"
                  class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2 text-sm"
                  placeholder="${escapeHtml(t.reminderTitlePlaceholder)}"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold mb-1">${escapeHtml(t.docLabelField)}</label>
                <input
                  type="text"
                  name="document_label"
                  value="${escapeHtml(reminderFormDraft.document_label)}"
                  class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2 text-sm"
                  placeholder="${escapeHtml(t.docLabelField)}"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold mb-1">${escapeHtml(t.deadlineDateLabel)}</label>
                <input
                  type="date"
                  name="deadline_date"
                  required
                  ${st.editingReminderId ? '' : `min="${localDateString()}"`}
                  value="${escapeHtml(reminderFormDraft.deadline_date)}"
                  class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2 text-sm font-mono-tabular"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold mb-1">${escapeHtml(t.notifyTimingLabel)}</label>
                <select
                  id="rem-form-offset"
                  name="offset_type"
                  class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2 text-sm"
                >
                  <option value="same_day" ${reminderFormDraft.offset_type === 'same_day' ? 'selected' : ''}>${escapeHtml(t.offsetSameDay)}</option>
                  <option value="one_day_before" ${reminderFormDraft.offset_type === 'one_day_before' ? 'selected' : ''}>${escapeHtml(t.offsetOneDay)}</option>
                  <option value="three_days_before" ${reminderFormDraft.offset_type === 'three_days_before' ? 'selected' : ''}>${escapeHtml(t.offsetThreeDays)}</option>
                  <option value="seven_days_before" ${reminderFormDraft.offset_type === 'seven_days_before' ? 'selected' : ''}>${escapeHtml(t.offsetSevenDays)}</option>
                  <option value="custom" ${reminderFormDraft.offset_type === 'custom' ? 'selected' : ''}>${escapeHtml(t.offsetCustom)}</option>
                </select>
              </div>
            </div>

            <div id="rem-custom-dt-wrap" class="${reminderFormDraft.offset_type === 'custom' ? '' : 'hidden'}">
              <label class="block text-xs font-semibold mb-1">${escapeHtml(t.customDateTimeLabel)}</label>
              <input
                id="rem-custom-dt-input"
                type="datetime-local"
                name="custom_datetime"
                ${reminderFormDraft.offset_type === 'custom' ? 'required' : ''}
                value="${escapeHtml(reminderFormDraft.custom_datetime)}"
                class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2 text-sm"
              />
            </div>

            <div>
              <label class="block text-xs font-semibold mb-1">${escapeHtml(t.notesLabel)}</label>
              <textarea
                rows="2"
                name="notes"
                class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2 text-sm"
                placeholder="${escapeHtml(t.notesPlaceholder)}"
              >${escapeHtml(reminderFormDraft.notes)}</textarea>
            </div>
            ${renderChannelChoices(reminderFormDraft.channels || accountChannels(user), Boolean(st.systemStatus?.pushConfigured), t)}
            <button type="submit" class="px-6 py-2.5 rounded-full bg-[#0A5C44] text-white text-sm font-bold">
              ${escapeHtml(st.editingReminderId ? t.updateReminderBtn : t.saveReminderBtn)}
            </button>
          </form>
        `
            : ''
        }

        <div class="space-y-3">
          ${
            shownList.length === 0
              ? `<div class="rounded-3xl bg-white border border-[#152922]/12 p-8 text-center text-sm text-[#4B6159]">
                  ${escapeHtml(t.noRemindersYet)}
                </div>`
              : shownList
                  .map(
                    (r) => `
                <div class="rounded-3xl bg-white border border-[#152922]/12 p-5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                  <div class="space-y-1">
                    <p class="text-xs font-semibold text-[#0A5C44]">
                      ${escapeHtml(r.document_label)} · ${escapeHtml(r.timezone)}
                    </p>
                    <h4 class="font-display text-base font-bold text-[#152922]">${escapeHtml(r.title)}</h4>
                    <div class="flex flex-wrap items-center gap-3 text-xs text-[#4B6159]">
                      <span class="inline-flex items-center gap-1 font-mono-tabular">
                        ${iconSvg('calendar', 'w-3.5 h-3.5')}
                        ${escapeHtml(t.deadlinePrefix)}: ${escapeHtml(r.deadline_date)}
                      </span>
                      <span class="inline-flex items-center gap-1 font-mono-tabular">
                        ${iconSvg('clock', 'w-3.5 h-3.5')}
                        ${escapeHtml(t.notifyPrefix)}:
                        ${escapeHtml(
                          new Date(r.remind_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })
                        )}
                      </span>
                    </div>
                    ${r.notes ? `<p class="text-xs text-[#4B6159] pt-1">${escapeHtml(r.notes)}</p>` : ''}
                    ${renderReminderDelivery(r, t)}
                  </div>

                  <div class="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      data-rem-toggle="${escapeHtml(r.id)}"
                      class="inline-flex items-center gap-1 px-3.5 py-2 rounded-full bg-[#0A5C44] text-white text-xs font-semibold"
                    >
                      ${iconSvg('check-circle', 'w-3.5 h-3.5')}
                      ${escapeHtml(r.status === 'completed' ? t.reopenBtn : t.markDoneBtn)}
                    </button>
                    <button
                      type="button"
                      data-rem-edit="${escapeHtml(r.id)}"
                      class="p-2 rounded-full bg-[#FBF6E6] hover:bg-[#F4EDD8] text-[#152922]"
                      aria-label="${escapeHtml(t.editReminderTitle)}"
                    >
                      ${iconSvg('edit', 'w-4 h-4')}
                    </button>
                    <button
                      type="button"
                      data-rem-delete="${escapeHtml(r.id)}"
                      class="p-2 rounded-full bg-[#FBF6E6] hover:bg-[#F25438]/15 text-[#F25438]"
                      aria-label="Delete"
                    >
                      ${iconSvg('trash', 'w-4 h-4')}
                    </button>
                  </div>
                </div>
              `
                  )
                  .join('')
          }
        </div>

        ${
          st.notificationLogs && st.notificationLogs.length > 0
            ? `
          <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-3">
            <h3 class="font-display text-base font-bold">${escapeHtml(t.emailLogTitle)}</h3>
            <div class="divide-y divide-[#152922]/10 text-xs">
              ${st.notificationLogs
                .map(
                  (log) => {
                    const channelNames = {
                      in_app: t.inAppNotificationsLabel,
                      email: t.emailNotificationsLabel,
                      browser_push: t.browserPushNotificationsLabel,
                    };
                    const channelStatuses = Object.entries(log.channels || {})
                      .map(([channel, result]) => {
                        const status = String(result.status || 'unknown').replace(
                          /_/g,
                          ' '
                        );
                        const failureNote =
                          result.status === 'failed' || result.status === 'partial'
                            ? ` — ${escapeHtml(result.note || '')}`
                            : '';
                        return `<span class="inline-flex rounded-full bg-[#F4EDD8] px-2.5 py-1">${escapeHtml(channelNames[channel] || channel)}: ${escapeHtml(status)}${failureNote}</span>`;
                      })
                      .join('');
                    return `
                  <div class="py-2.5 flex flex-wrap items-center justify-between gap-2">
                    <span>
                      <strong>${escapeHtml(log.delivery_status)}</strong> — ${escapeHtml(log.delivery_note)}
                    </span>
                    <span class="font-mono-tabular text-[#4B6159]">
                      ${escapeHtml(new Date(log.sent_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }))}
                    </span>
                    ${channelStatuses ? `<div class="w-full flex flex-wrap gap-2">${channelStatuses}</div>` : ''}
                  </div>
                `;
                  }
                )
                .join('')}
            </div>
          </section>
        `
            : ''
        }
      </div>
    `;
  }

  if (st.activeTab === 'history') {
    return `
      <div class="space-y-6">
        <div class="rounded-2xl bg-[#0A5C44] text-white p-4 text-xs sm:text-sm flex items-center gap-3">
          ${iconSvg('shield-check', 'w-5 h-5 text-[#FFD233] shrink-0')}
          <span>${escapeHtml(t.historyPrivacyNotice)}</span>
        </div>

        ${
          st.historyViewing
            ? `
          <div class="space-y-4">
            <button type="button" id="hist-back-btn" class="inline-flex items-center gap-1.5 text-sm font-bold text-[#0A5C44] hover:underline">
              ${escapeHtml(t.backToHistoryBtn)}
            </button>
            <div id="hist-result-slot"></div>
          </div>
        `
            : st.analyses.length === 0
              ? `<div class="rounded-3xl bg-white border border-[#152922]/12 p-10 text-center text-sm text-[#4B6159]">
                  ${escapeHtml(t.noHistoryYet)}
                </div>`
              : `<div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                  ${st.analyses
                    .map(
                      (a) => `
                    <div class="rounded-3xl bg-white border border-[#152922]/12 p-6 flex flex-col justify-between gap-4">
                      <div class="space-y-1.5">
                        <p class="text-xs font-semibold text-[#0A5C44]">
                          ${escapeHtml(a.document_category || a.classification)} ·
                          ${escapeHtml(t.stateNames[a.selected_state] || a.selected_state)}
                        </p>
                        <h3 class="font-display text-lg font-bold text-[#152922]">
                          ${escapeHtml(a.document_label || a.document_type)}
                        </h3>
                        <p class="text-xs text-[#4B6159]">
                          ${escapeHtml(a.issuing_department)} · ${escapeHtml(
                            t.languageNames[a.language] || a.language
                          )} ·
                          <span class="font-mono-tabular">
                            ${escapeHtml(a.created_at ? new Date(a.created_at).toLocaleDateString('en-IN') : '')}
                          </span>
                        </p>
                        <p class="text-xs text-[#152922] line-clamp-2 pt-1">
                          ${escapeHtml(a.summary || a.short_classification_message)}
                        </p>
                      </div>

                      <div class="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-[#152922]/10">
                        <div class="flex items-center gap-2">
                          <button
                            type="button"
                            data-hist-view="${escapeHtml(a.analysis_id)}"
                            class="px-4 py-1.5 rounded-full bg-[#0A5C44] text-white text-xs font-semibold"
                          >
                            ${escapeHtml(t.viewAnalysisBtn)}
                          </button>
                          ${
                            a.is_project_relevant
                              ? `
                            <button
                              type="button"
                              data-hist-listen="${escapeHtml(a.analysis_id)}"
                              class="px-3.5 py-1.5 rounded-full bg-[#FFD233] text-[#152922] text-xs font-semibold"
                            >
                              ${escapeHtml(t.listenAgainBtn)}
                            </button>
                          `
                              : ''
                          }
                        </div>
                        <button
                          type="button"
                          data-hist-delete="${escapeHtml(a.analysis_id)}"
                          class="p-2 rounded-full text-[#F25438] hover:bg-[#F25438]/10"
                          aria-label="Delete"
                        >
                          ${iconSvg('trash', 'w-4 h-4')}
                        </button>
                      </div>
                    </div>
                  `
                    )
                    .join('')}
                </div>`
        }
      </div>
    `;
  }

  if (st.activeTab === 'notifications') {
    const notifications = Array.isArray(st.notifications) ? st.notifications : [];
    const unreadCount = Number(st.notificationUnreadCount) || 0;
    const inAppEnabled = Boolean(
      (user.notification_preferences || DEFAULT_NOTIFICATION_PREFERENCES).in_app
    );
    return `
      <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 class="font-display text-xl font-bold">${escapeHtml(t.notificationsTitle)}</h2>
            <p class="text-xs text-[#4B6159]">${escapeHtml(t.unreadNotificationsLabel)}: ${unreadCount}</p>
          </div>
          <button
            type="button"
            id="notifications-mark-all-read"
            ${unreadCount ? '' : 'disabled'}
            class="px-4 py-2 rounded-full bg-[#0A5C44] text-white text-xs font-semibold disabled:opacity-40"
          >
            ${escapeHtml(t.markAllNotificationsRead)}
          </button>
        </div>

        ${
          st.notificationError
            ? `<p class="text-xs font-semibold text-[#F25438]">${escapeHtml(st.notificationError)}</p>`
            : ''
        }
        ${
          !inAppEnabled
            ? `<p class="rounded-2xl bg-[#FBF6E6] p-4 text-sm text-[#4B6159]">${escapeHtml(t.inAppNotificationsOptInHint)}</p>`
            : ''
        }
        ${
          st.notificationsLoading && notifications.length === 0
            ? `<p role="status" class="rounded-2xl bg-[#FBF6E6] p-4 text-sm text-[#4B6159] flex items-center gap-2">
                ${iconSvg('loader', 'w-4 h-4 animate-spin')} ${escapeHtml(t.notificationsLoading)}
              </p>`
            : notifications.length === 0
              ? `<p class="rounded-2xl bg-[#FBF6E6] p-4 text-sm text-[#4B6159]">${escapeHtml(t.noNotificationsYet)}</p>`
              : `<div class="space-y-3">
                  ${notifications
                    .map(
                      (item) => `
                    <article class="rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3 ${
                      item.read_at ? 'bg-[#FBF6E6]' : 'bg-[#0A5C44]/10 border border-[#0A5C44]/20'
                    }">
                      <div class="space-y-1">
                        <p class="text-sm font-bold text-[#152922]">
                          ${item.read_at ? '' : '<span class="inline-block w-2 h-2 rounded-full bg-[#F25438] mr-1.5 align-middle" aria-hidden="true"></span>'}
                          ${escapeHtml(item.title)}
                        </p>
                        ${item.message ? `<p class="text-xs text-[#152922]">${escapeHtml(item.message)}</p>` : ''}
                        <p class="text-xs text-[#4B6159]">
                          ${escapeHtml(t.deadlineNotificationLabel)}:
                          <span class="font-mono-tabular font-semibold">${escapeHtml(item.deadline_date)}</span>
                        </p>
                        <p class="text-[11px] text-[#4B6159]">
                          ${escapeHtml(new Date(item.created_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }))} · IST
                        </p>
                      </div>
                      ${
                        item.read_at
                          ? `<span class="text-[11px] font-semibold text-[#4B6159]">${escapeHtml(t.notificationReadLabel)}</span>`
                          : `<button type="button" data-notification-read="${escapeHtml(item.id)}" class="px-3 py-1.5 rounded-full bg-white text-[#0A5C44] text-xs font-semibold">${escapeHtml(t.markNotificationRead)}</button>`
                      }
                    </article>
                  `
                    )
                    .join('')}
                </div>`
        }
      </section>
    `;
  }

  if (st.activeTab === 'portals') {
    return `
      <div class="space-y-5">
        <div class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-4">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div>
              <h2 class="font-display text-xl font-bold">${escapeHtml(t.portalsSectionTitle)}</h2>
              <p class="text-xs text-[#4B6159]">${escapeHtml(t.portalsSectionDesc)}</p>
            </div>
            <div class="relative w-full sm:w-64">
              <span class="text-[#4B6159] absolute left-3 top-2.5 pointer-events-none">
                ${iconSvg('search', 'w-4 h-4')}
              </span>
              <input
                id="portals-search-input"
                type="text"
                value="${escapeHtml(st.portalQuery)}"
                placeholder="${escapeHtml(t.searchPortalsPlaceholder)}"
                class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] pl-9 pr-3 py-2 text-xs"
              />
            </div>
          </div>

          <div class="flex flex-wrap gap-2">
            <button
              type="button"
              data-dir-state="All"
              class="px-3.5 py-1.5 rounded-full text-xs font-semibold ${
                st.portalStateFilter === 'All' ? 'bg-[#0A5C44] text-white' : 'bg-[#FBF6E6] text-[#152922]'
              }"
            >
              ${escapeHtml(t.allFilterLabel)}
            </button>
            ${SUPPORTED_STATES.map(
              (stateOpt) => `
              <button
                type="button"
                data-dir-state="${escapeHtml(stateOpt)}"
                class="px-3.5 py-1.5 rounded-full text-xs font-semibold ${
                  st.portalStateFilter === stateOpt
                    ? 'bg-[#0A5C44] text-white'
                    : 'bg-[#FBF6E6] text-[#152922]'
                }"
              >
                ${escapeHtml(t.stateNames[stateOpt])}
              </button>
            `
            ).join('')}
          </div>
        </div>

        <div id="portals-results-grid" class="grid grid-cols-1 md:grid-cols-2 gap-4"></div>
      </div>
    `;
  }

  // PROFILE TAB
  const notificationPreferences = {
    ...DEFAULT_NOTIFICATION_PREFERENCES,
    ...(user.notification_preferences || {}),
  };
  const pushConfigured = Boolean(st.systemStatus?.pushConfigured);
  return `
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
      <form id="prof-update-form" class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-4">
        <h2 class="font-display text-xl font-bold">${escapeHtml(t.profileTitle)}</h2>
        ${st.profMsg ? `<p class="text-xs font-semibold text-[#0A5C44]">${escapeHtml(st.profMsg)}</p>` : ''}
        ${st.profErr ? `<p class="text-xs font-semibold text-[#F25438]">${escapeHtml(st.profErr)}</p>` : ''}
        <div>
          <label class="block text-xs font-semibold mb-1">${escapeHtml(t.authFullNameLabel)}</label>
          <input
            type="text"
            name="full_name"
            required
            value="${escapeHtml(user.full_name)}"
            class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2.5 text-sm"
          />
        </div>
        <div>
          <label class="block text-xs font-semibold mb-1">${escapeHtml(t.emailFieldLabel)}</label>
          <input
            type="email"
            disabled
            value="${escapeHtml(user.email)}"
            class="w-full rounded-xl border border-[#152922]/10 bg-[#F4EDD8] px-3.5 py-2.5 text-sm text-[#4B6159]"
          />
        </div>
        <div>
          <label class="block text-xs font-semibold mb-1">${escapeHtml(t.defaultStateLabel)}</label>
          <select
            name="preferred_state"
            class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2.5 text-sm"
          >
            ${SUPPORTED_STATES.map(
              (stateOpt) => `
              <option value="${escapeHtml(stateOpt)}" ${
                user.preferred_state === stateOpt ? 'selected' : ''
              }>
                ${escapeHtml(t.stateNames[stateOpt])}
              </option>
            `
            ).join('')}
          </select>
        </div>
        <div>
          <label class="block text-xs font-semibold mb-1">${escapeHtml(t.preferredLanguageLabel)}</label>
          <select
            id="prof-lang-select"
            class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2.5 text-sm"
          >
            ${SUPPORTED_LANGUAGES.map(
              (lang) => `
              <option value="${escapeHtml(lang)}" ${st.language === lang ? 'selected' : ''}>
                ${escapeHtml(t.languageNames[lang])}
              </option>
            `
            ).join('')}
          </select>
        </div>
        <button type="submit" class="px-6 py-2.5 rounded-full bg-[#0A5C44] text-white text-sm font-bold">
          ${escapeHtml(t.saveChangesBtn)}
        </button>
      </form>

      <div class="space-y-6">
        <form id="prof-pwd-form" class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-4">
          <h3 class="font-display text-lg font-bold">${escapeHtml(t.changePasswordTitle)}</h3>
          ${st.pwdMsg ? `<p class="text-xs font-semibold text-[#0A5C44]">${escapeHtml(st.pwdMsg)}</p>` : ''}
          ${st.pwdErr ? `<p class="text-xs font-semibold text-[#F25438]">${escapeHtml(st.pwdErr)}</p>` : ''}
          <div>
            <label class="block text-xs font-semibold mb-1">${escapeHtml(t.currentPasswordLabel)}</label>
            <input
              type="password"
              name="current_password"
              required
              class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2 text-sm"
            />
          </div>
          <div>
            <label class="block text-xs font-semibold mb-1">${escapeHtml(t.authNewPasswordLabel)}</label>
            <input
              type="password"
              name="new_password"
              required
              minlength="8"
              class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2 text-sm"
            />
          </div>
          <div>
            <label class="block text-xs font-semibold mb-1">${escapeHtml(t.authConfirmNewPasswordLabel)}</label>
            <input
              type="password"
              name="confirm_password"
              required
              minlength="8"
              class="w-full rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3.5 py-2 text-sm"
            />
          </div>
          <button type="submit" class="px-6 py-2.5 rounded-full bg-[#F25438] text-white text-sm font-bold">
            ${escapeHtml(t.updatePasswordBtn)}
          </button>
        </form>

        <form id="prof-notification-form" class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-4">
          <div>
            <h3 class="font-display text-lg font-bold">${escapeHtml(t.notificationPreferencesTitle)}</h3>
            <p class="text-xs text-[#4B6159] mt-1">${escapeHtml(t.notificationPreferencesDesc)}</p>
          </div>
          ${st.notificationPrefMsg ? `<p class="text-xs font-semibold text-[#0A5C44]">${escapeHtml(st.notificationPrefMsg)}</p>` : ''}
          ${st.notificationPrefErr ? `<p class="text-xs font-semibold text-[#F25438]">${escapeHtml(st.notificationPrefErr)}</p>` : ''}
          <label class="flex items-start gap-3 text-sm">
            <input type="checkbox" name="in_app" ${notificationPreferences.in_app ? 'checked' : ''} class="mt-0.5 accent-[#0A5C44]" />
            <span><strong>${escapeHtml(t.inAppNotificationsLabel)}</strong><span class="block text-xs text-[#4B6159]">${escapeHtml(t.inAppNotificationsDesc)}</span></span>
          </label>
          <label class="flex items-start gap-3 text-sm">
            <input type="checkbox" name="email" ${notificationPreferences.email ? 'checked' : ''} class="mt-0.5 accent-[#0A5C44]" />
            <span><strong>${escapeHtml(t.emailNotificationsLabel)}</strong><span class="block text-xs text-[#4B6159]">${escapeHtml(t.emailNotificationsDesc)}</span></span>
          </label>
          <label class="flex items-start gap-3 text-sm">
            <input type="checkbox" name="browser_push" ${notificationPreferences.browser_push ? 'checked' : ''} ${
              !pushConfigured && !notificationPreferences.browser_push ? 'disabled' : ''
            } class="mt-0.5 accent-[#0A5C44]" />
            <span><strong>${escapeHtml(t.browserPushNotificationsLabel)}</strong><span class="block text-xs text-[#4B6159]">${escapeHtml(t.browserPushNotificationsDesc)}</span>
              ${
                !pushConfigured
                  ? `<span class="block text-xs text-[#F25438]">${escapeHtml(t.browserPushUnavailable)}</span>`
                  : ''
              }
            </span>
          </label>
          <button type="submit" class="px-6 py-2.5 rounded-full bg-[#0A5C44] text-white text-sm font-bold">
            ${escapeHtml(t.saveNotificationPreferencesBtn)}
          </button>
        </form>

        ${
          st.systemStatus
            ? `
          <div class="rounded-3xl bg-[#F4EDD8] border border-[#152922]/10 p-5 text-xs space-y-1.5">
            <div class="flex items-center gap-2 font-bold text-[#0A5C44]">
              ${iconSvg('book-open', 'w-4 h-4')}
              <span>${escapeHtml(t.storageDetailsTitle)}</span>
            </div>
            <p>
              ${escapeHtml(t.databaseModeLabel)}:
              <strong>
                ${escapeHtml(
                  st.systemStatus.databaseMode === 'mongodb_atlas'
                    ? `${t.dbAtlasLabel} (${st.systemStatus.databaseName || ''})`
                    : t.dbLocalLabel
                )}
              </strong>
            </p>
            <p>
              ${escapeHtml(t.emailServiceLabel)}:
              <strong>${escapeHtml(st.systemStatus.smtpConfigured ? t.smtpActiveLabel : t.smtpPreviewLabel)}</strong>
            </p>
            <p class="text-[#4B6159]">
              LLM: <strong>${escapeHtml(st.systemStatus.llmProvider || 'gemini')}</strong> ·
              OCR: <strong>${escapeHtml(st.systemStatus.ocrProvider || 'auto')}</strong> ·
              Speech: <strong>${escapeHtml(st.systemStatus.ttsProvider || 'browser_web_speech')}</strong>
            </p>
          </div>
        `
            : ''
        }
      </div>
    </div>
  `;
}

function wireTabEvents(container, st, t, user, handlers) {
  if (st.activeTab === 'overview') {
    container.querySelector('#ov-quick-analyze')?.addEventListener('click', () => {
      setState({ activeTab: 'analyze' });
    });
    container.querySelector('#ov-manage-reminders')?.addEventListener('click', () => {
      setState({ activeTab: 'reminders' });
    });
    container.querySelector('#ov-view-history')?.addEventListener('click', () => {
      setState({ activeTab: 'history' });
    });
    container.querySelectorAll('[data-ov-analysis-id]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const found = st.analyses.find((a) => a.analysis_id === btn.dataset.ovAnalysisId);
        if (found) {
          setState({
            historyViewing: found,
            historyAutoPlay: false,
            activeTab: 'history',
          });
        }
      });
    });
  }

  if (st.activeTab === 'analyze') {
    container.querySelector('#an-change-state')?.addEventListener('click', () => {
      stopVoiceAssistantSpeech();
      if (st.filePreviewUrl) URL.revokeObjectURL(st.filePreviewUrl);
      forgetPdfPassword();
      setState({
        selectedState: '',
        selectedFile: null,
        filePreviewUrl: '',
        activeAnalysis: null,
        analyzeError: '',
        pdfPasswordPrompt: '',
      });
    });

    const pdfPasswordInput = container.querySelector('#an-pdf-password');
    if (pdfPasswordInput) {
      // The dashboard re-renders on any state change; keep what was typed.
      pdfPasswordInput.value = pdfPasswordDraft;
      pdfPasswordInput.addEventListener('input', (e) => {
        pdfPasswordDraft = e.target.value;
      });
      if (!document.activeElement || document.activeElement === document.body) {
        pdfPasswordInput.focus();
      }
    }
    container.querySelector('#an-pdf-password-form')?.addEventListener('submit', (e) => {
      e.preventDefault();
      pdfPassword = pdfPasswordDraft;
      pdfPasswordDraft = '';
      void runDocumentAnalysis(false);
    });

    container.querySelectorAll('[data-select-state]').forEach((btn) => {
      btn.addEventListener('click', () => {
        setState({
          selectedState: btn.dataset.selectState,
          analyzeError: '',
        });
      });
    });

    container.querySelector('#an-output-lang')?.addEventListener('change', (e) => {
      void handleGlobalLanguageSwitch(e.target.value, handlers);
    });

    const fileInput = container.querySelector('#an-file-input');
    const dropzone = container.querySelector('#an-dropzone');

    container.querySelector('#an-browse-btn')?.addEventListener('click', () => {
      fileInput?.click();
    });

    fileInput?.addEventListener('change', (e) => {
      handleFileChosen(e.target.files?.[0] || null);
    });

    dropzone?.addEventListener('dragover', (e) => {
      e.preventDefault();
      if (!getState().isDragging) setState({ isDragging: true });
    });
    dropzone?.addEventListener('dragleave', () => {
      if (getState().isDragging) setState({ isDragging: false });
    });
    dropzone?.addEventListener('drop', (e) => {
      e.preventDefault();
      setState({ isDragging: false }, false);
      handleFileChosen(e.dataTransfer.files?.[0] || null);
    });

    container.querySelector('#an-remove-file')?.addEventListener('click', () => {
      stopVoiceAssistantSpeech();
      handleFileChosen(null);
    });

    container.querySelector('#an-submit-btn')?.addEventListener('click', () => {
      void runDocumentAnalysis(false);
    });

    const resultSlot = container.querySelector('#an-result-slot');
    if (resultSlot && st.activeAnalysis && !st.analyzing) {
      renderAnalysisResult(resultSlot, {
        analysis: st.activeAnalysis,
        reminders: st.reminders,
        defaultChannels: accountChannels(user),
        pushConfigured: Boolean(st.systemStatus?.pushConfigured),
        translating: st.translatingResult,
        autoPlayVoice: st.autoPlayVoice,
        onLanguageSwitch: (nextLang) => handleGlobalLanguageSwitch(nextLang, handlers),
        onConfirmStateMismatch: (detectedState) => {
          const matchedState = SUPPORTED_STATES.includes(detectedState)
            ? detectedState
            : 'Central Government / Not Sure';
          setState({ selectedState: matchedState }, false);
          void runDocumentAnalysis(true, matchedState);
        },
        onReminderCreated: () => void refreshWorkspaceData(),
        onOpenReminders: () => {
          stopVoiceAssistantSpeech();
          setState({ activeTab: 'reminders' });
        },
      });
    }
  }

  if (st.activeTab === 'reminders') {
    container.querySelectorAll('[data-rem-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        setState({ reminderTab: btn.dataset.remTab });
      });
    });

    container.querySelector('#rem-new-btn')?.addEventListener('click', () => {
      reminderFormDraft = {
        title: '',
        document_label: '',
        deadline_date: '',
        offset_type: 'one_day_before',
        custom_datetime: '',
        notes: '',
        channels: accountChannels(user),
      };
      setState({
        editingReminderId: null,
        showCreateReminder: true,
        remMsg: '',
        remErr: '',
      });
    });

    container.querySelector('#rem-close-form')?.addEventListener('click', () => {
      setState({ showCreateReminder: false, editingReminderId: null });
    });

    const remOffsetSel = container.querySelector('#rem-form-offset');
    const remCustomWrap = container.querySelector('#rem-custom-dt-wrap');
    const remCustomInput = container.querySelector('#rem-custom-dt-input');
    remOffsetSel?.addEventListener('change', () => {
      if (!remCustomWrap || !remCustomInput) return;
      if (remOffsetSel.value === 'custom') {
        remCustomWrap.classList.remove('hidden');
        remCustomInput.required = true;
      } else {
        remCustomWrap.classList.add('hidden');
        remCustomInput.required = false;
      }
    });

    container.querySelector('#rem-modal-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (reminderRequestInFlight) return;
      reminderRequestInFlight = true;
      const form = e.currentTarget;
      const submitButton = form.querySelector('button[type="submit"]');
      if (submitButton) submitButton.disabled = true;
      const fd = new FormData(form);
      const offsetType = String(fd.get('offset_type') || 'one_day_before');
      const customDt = String(fd.get('custom_datetime') || '');
      const channels = readChannelChoices(fd);
      if (!Object.values(channels).some(Boolean)) {
        reminderRequestInFlight = false;
        if (submitButton) submitButton.disabled = false;
        setState({ remErr: t.noChannelSelectedErr, remMsg: '' });
        return;
      }
      try {
        if (st.editingReminderId) {
          await api.updateReminder(st.editingReminderId, {
            title: String(fd.get('title') || '').trim(),
            notes: String(fd.get('notes') || '').trim(),
            document_label: String(fd.get('document_label') || '').trim(),
            deadline_date: String(fd.get('deadline_date') || ''),
            offset_type: offsetType,
            custom_datetime: offsetType === 'custom' ? customDt : undefined,
            channels,
          });
          setState({
            showCreateReminder: false,
            editingReminderId: null,
            remMsg: t.reminderSavedMsg,
            remErr: '',
          });
        } else {
          await api.createReminder({
            title: String(fd.get('title') || '').trim(),
            document_label: String(fd.get('document_label') || '').trim() || 'Citizen Document',
            deadline_date: String(fd.get('deadline_date') || ''),
            offset_type: offsetType,
            custom_datetime: offsetType === 'custom' ? customDt : undefined,
            notes: String(fd.get('notes') || '').trim(),
            channels,
          });
          setState({
            showCreateReminder: false,
            editingReminderId: null,
            remMsg: t.reminderSavedMsg,
            remErr: '',
          });
        }
        await refreshWorkspaceData();
      } catch (err) {
        setState({ remErr: err.message || t.errorGeneric, remMsg: '' });
      } finally {
        reminderRequestInFlight = false;
        if (submitButton?.isConnected) submitButton.disabled = false;
      }
    });

    container.querySelectorAll('[data-rem-toggle]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        try {
          await api.toggleCompleteReminder(btn.dataset.remToggle);
          setState({ remErr: '', remMsg: '' }, false);
          await refreshWorkspaceData();
        } catch (err) {
          btn.disabled = false;
          setState({ remErr: err.message || t.errorGeneric, remMsg: '' });
        }
      });
    });

    container.querySelectorAll('[data-rem-edit]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const rem = st.reminders.find((r) => r.id === btn.dataset.remEdit);
        if (!rem) return;
        reminderFormDraft = {
          title: rem.title || '',
          document_label: rem.document_label || '',
          deadline_date: String(rem.deadline_date || '').slice(0, 10),
          offset_type: rem.offset_type || 'one_day_before',
          custom_datetime: reminderDateTimeInput(rem.remind_at),
          notes: rem.notes || '',
          channels: { ...accountChannels(user), ...(rem.channels || {}) },
        };
        setState({
          editingReminderId: rem.id,
          showCreateReminder: true,
          remMsg: '',
          remErr: '',
        });
      });
    });

    container.querySelectorAll('[data-rem-delete]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!window.confirm(t.deleteReminderConfirm)) return;
        btn.disabled = true;
        try {
          await api.deleteReminder(btn.dataset.remDelete);
          setState({ remErr: '', remMsg: '' }, false);
          await refreshWorkspaceData();
        } catch (err) {
          btn.disabled = false;
          setState({ remErr: err.message || t.errorGeneric, remMsg: '' });
        }
      });
    });
  }

  if (st.activeTab === 'notifications') {
    container.querySelector('#notifications-mark-all-read')?.addEventListener('click', async () => {
      try {
        await api.markAllNotificationsRead();
        await refreshNotifications();
      } catch (err) {
        setState({ notificationError: err.message || t.errorGeneric });
      }
    });

    container.querySelectorAll('[data-notification-read]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          btn.disabled = true;
          await api.markNotificationRead(btn.dataset.notificationRead);
          await refreshNotifications();
        } catch (err) {
          setState({ notificationError: err.message || t.errorGeneric });
        }
      });
    });
  }

  if (st.activeTab === 'history') {
    container.querySelector('#hist-back-btn')?.addEventListener('click', () => {
      stopVoiceAssistantSpeech();
      setState({ historyViewing: null, historyAutoPlay: false });
    });

    const histResultSlot = container.querySelector('#hist-result-slot');
    if (histResultSlot && st.historyViewing) {
      renderAnalysisResult(histResultSlot, {
        analysis: st.historyViewing,
        reminders: st.reminders,
        defaultChannels: accountChannels(user),
        pushConfigured: Boolean(st.systemStatus?.pushConfigured),
        translating: st.translatingResult,
        autoPlayVoice: st.historyAutoPlay,
        onLanguageSwitch: (nextLang) => handleGlobalLanguageSwitch(nextLang, handlers),
        onReminderCreated: () => void refreshWorkspaceData(),
        onOpenReminders: () => {
          stopVoiceAssistantSpeech();
          setState({ activeTab: 'reminders' });
        },
      });
    }

    container.querySelectorAll('[data-hist-view]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const found = st.analyses.find((a) => a.analysis_id === btn.dataset.histView);
        if (found) setState({ historyViewing: found, historyAutoPlay: false });
      });
    });

    container.querySelectorAll('[data-hist-listen]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const found = st.analyses.find((a) => a.analysis_id === btn.dataset.histListen);
        if (found) {
          allowVoiceAutoPlayAgain(); // an explicit request: play even if heard before
          setState({ historyViewing: found, historyAutoPlay: true });
        }
      });
    });

    container.querySelectorAll('[data-hist-delete]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!window.confirm(t.deleteAnalysisConfirm)) return;
        btn.disabled = true;
        try {
          await api.deleteAnalysis(btn.dataset.histDelete);
          await refreshWorkspaceData();
        } catch (err) {
          btn.disabled = false;
          setState({ workspaceError: err.message || t.errorGeneric });
        }
      });
    });
  }

  if (st.activeTab === 'portals') {
    const grid = container.querySelector('#portals-results-grid');
    if (grid) {
      paintPortalsGrid(grid, st.portals || [], t, st.portalError);
    }

    container.querySelector('#portals-search-input')?.addEventListener('input', (e) => {
      setState({ portalQuery: e.target.value }, false);
      // Wait for a pause in typing instead of sending one request per keystroke.
      clearTimeout(portalSearchTimer);
      portalSearchTimer = setTimeout(() => void loadDirectoryPortals(), 300);
    });

    container.querySelectorAll('[data-dir-state]').forEach((btn) => {
      btn.addEventListener('click', () => {
        setState({ portalStateFilter: btn.dataset.dirState });
        void loadDirectoryPortals();
      });
    });
  }

  if (st.activeTab === 'profile') {
    container.querySelector('#prof-lang-select')?.addEventListener('change', (e) => {
      void handleGlobalLanguageSwitch(e.target.value, handlers);
    });

    container.querySelector('#prof-update-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(e.currentTarget);
      setState({ profMsg: '', profErr: '' }, false);
      try {
        const res = await api.updateProfile({
          full_name: String(fd.get('full_name') || '').trim(),
          preferred_state: String(fd.get('preferred_state') || user.preferred_state),
        });
        setState({ user: res.user, profMsg: t.profileSavedMsg, profErr: '' });
      } catch (err) {
        setState({ profErr: err.message || t.errorGeneric, profMsg: '' });
      }
    });

    container.querySelector('#prof-pwd-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(e.currentTarget);
      setState({ pwdMsg: '', pwdErr: '' }, false);
      try {
        const res = await api.updatePassword({
          current_password: String(fd.get('current_password') || ''),
          new_password: String(fd.get('new_password') || ''),
          confirm_password: String(fd.get('confirm_password') || ''),
        });
        // The server signs out other sessions on a password change and returns a fresh token for this one.
        if (res.token) setAuthToken(res.token);
        setState({ pwdMsg: res.message, pwdErr: '' });
      } catch (err) {
        setState({ pwdErr: err.message || t.errorGeneric, pwdMsg: '' });
      }
    });

    container.querySelector('#prof-notification-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const form = new FormData(e.currentTarget);
      setState({ notificationPrefMsg: '', notificationPrefErr: '' }, false);
      try {
        const browserPush = form.has('browser_push');
        const wasBrowserPushEnabled = Boolean(
          user.notification_preferences?.browser_push
        );
        if (browserPush) await enableBrowserPush();
        const res = await api.updateNotificationPreferences({
          in_app: form.has('in_app'),
          email: form.has('email'),
          browser_push: browserPush,
        });
        setState({ user: res.user }, false);
        if (!browserPush && wasBrowserPushEnabled) await disableBrowserPush();
        setState({
          notificationPrefMsg: t.notificationPreferencesSaved,
          notificationPrefErr: '',
        });
      } catch (err) {
        setState({
          notificationPrefErr:
            err?.code === 'push_permission_denied'
              ? t.pushPermissionDeniedHelp
              : err.message || t.errorGeneric,
          notificationPrefMsg: '',
        });
      }
    });
  }
}

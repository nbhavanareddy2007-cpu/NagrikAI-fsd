import { SUPPORTED_LANGUAGES, UI_TRANSLATIONS } from '../i18n.js';
import { getState, setAuthToken, setState } from '../state.js';
import { api, ApiError } from '../api.js';
import { escapeHtml, iconSvg } from '../utils/dom.js';

const EMAIL_REGEX = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/;
let authRequestInFlight = false;

/**
 * The page is rebuilt on every state change (errors, loading, language), which
 * would wipe what the user typed. Capture the on-screen form before rebuilding...
 */
function captureAuthForm(container) {
  const form = container.querySelector('form[id^="auth-"]');
  if (!form) return null;
  const values = {};
  for (const el of form.elements) {
    if (el.name && el.tagName === 'INPUT') values[el.name] = el.value;
  }
  const active = document.activeElement;
  return {
    id: form.id,
    values,
    focusedName: active && form.contains(active) && active.name ? active.name : '',
  };
}

/** ...and put it back when the same form is shown again. */
function restoreAuthForm(container, snapshot) {
  if (!snapshot) return;
  const form = container.querySelector(`#${snapshot.id}`);
  if (!form) return; // a different form (e.g. moved on to verification): start fresh
  for (const [name, value] of Object.entries(snapshot.values)) {
    const field = form.elements.namedItem(name);
    if (field && value) field.value = value;
  }
  const focused = snapshot.focusedName && form.elements.namedItem(snapshot.focusedName);
  if (focused && typeof focused.focus === 'function') focused.focus();
}

function showEmailVerification(email, info) {
  setState({
    authLoading: false,
    authError: '',
    authInfo: info,
    authPendingEmail: email,
    view: 'verify-email',
  });
}

export function renderAuthPages(container, handlers) {
  const st = getState();
  const t = UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English;
  const mode = st.view; // 'login' | 'signup' | 'reset-password'
  const typed = captureAuthForm(container);

  container.innerHTML = `
    <div class="min-h-screen bg-[#0A5C44] flex flex-col justify-between p-6">
      <header class="max-w-6xl w-full mx-auto flex items-center justify-between">
        <button
          type="button"
          id="auth-back-home"
          class="inline-flex items-center gap-2 text-sm font-semibold text-white hover:text-[#FFD233] transition-colors"
        >
          ${iconSvg('arrow-left', 'w-4 h-4')}
          ${escapeHtml(t.backHomeBtn)}
        </button>

        <select
          id="auth-lang-select"
          class="rounded-full bg-white/10 border border-white/20 px-4 py-1.5 text-xs font-semibold text-white"
          aria-label="${escapeHtml(t.navLanguages)}"
        >
          ${SUPPORTED_LANGUAGES.map(
            (lang) => `
            <option value="${escapeHtml(lang)}" class="text-[#152922]" ${
              st.language === lang ? 'selected' : ''
            }>
              ${escapeHtml(t.languageNames[lang])}
            </option>
          `
          ).join('')}
        </select>
      </header>

      <main class="max-w-5xl w-full mx-auto my-8 grid grid-cols-1 lg:grid-cols-12 gap-8 items-center">
        <div class="lg:col-span-5 text-white space-y-5">
          <div class="inline-flex items-center gap-2">
            <span class="w-9 h-9 rounded-xl bg-[#FFD233] text-[#152922] font-display font-black flex items-center justify-center">
              N
            </span>
            <span class="font-display text-2xl font-extrabold">${escapeHtml(t.brandName)}</span>
          </div>
          <h1 class="font-display text-3xl sm:text-4xl font-extrabold leading-tight text-balance">
            ${escapeHtml(t.authTagline)}
          </h1>
          <ul class="space-y-3 text-sm text-[#D7ECE2]">
            <li class="flex items-start gap-2.5">
              ${iconSvg('check-circle', 'w-4 h-4 text-[#FFD233] shrink-0 mt-0.5')}
              <span>${escapeHtml(t.authBullet1)}</span>
            </li>
            <li class="flex items-start gap-2.5">
              ${iconSvg('check-circle', 'w-4 h-4 text-[#FFD233] shrink-0 mt-0.5')}
              <span>${escapeHtml(t.authBullet2)}</span>
            </li>
            <li class="flex items-start gap-2.5">
              ${iconSvg('check-circle', 'w-4 h-4 text-[#FFD233] shrink-0 mt-0.5')}
              <span>${escapeHtml(t.authBullet3)}</span>
            </li>
          </ul>
        </div>

        <div class="lg:col-span-7 rounded-[2rem] bg-[#FBF6E6] text-[#152922] p-7 sm:p-10">
          ${
            st.authError
              ? `<div class="mb-5 rounded-2xl bg-[#F25438]/12 border border-[#F25438]/30 px-4 py-3 text-sm font-medium text-[#B32E17]">
                  ${escapeHtml(st.authError)}
                </div>`
              : ''
          }
          ${
            st.authInfo
              ? `<div class="mb-5 rounded-2xl bg-[#0A5C44]/10 border border-[#0A5C44]/25 px-4 py-3 text-sm font-medium text-[#0A5C44]">
                  ${escapeHtml(st.authInfo)}
                </div>`
              : ''
          }

          ${
            mode === 'signup'
              ? `
            <form id="auth-signup-form" class="space-y-4">
              <div>
                <h2 class="font-display text-2xl font-extrabold">${escapeHtml(t.authSignupTitle)}</h2>
                <p class="text-sm text-[#4B6159] mt-1">${escapeHtml(t.authSignupSubtitle)}</p>
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authFullNameLabel)}</label>
                <input
                  type="text"
                  name="full_name"
                  required
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                  placeholder="Aarav Sharma"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authEmailLabel)}</label>
                <input
                  type="email"
                  name="email"
                  required
                  value="${escapeHtml(st.authPendingEmail)}"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                  placeholder="citizen@example.com"
                />
              </div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authPasswordLabel)}</label>
                  <input
                    type="password"
                    name="password"
                    required
                    minlength="8"
                    class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                    placeholder="********"
                  />
                </div>
                <div>
                  <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authConfirmPasswordLabel)}</label>
                  <input
                    type="password"
                    name="confirm_password"
                    required
                    minlength="8"
                    class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                    placeholder="********"
                  />
                </div>
              </div>
              <button
                type="submit"
                ${st.authLoading ? 'disabled' : ''}
                class="w-full py-3 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white font-bold text-sm transition-colors disabled:opacity-50"
              >
                ${escapeHtml(st.authLoading ? t.authCreatingAccountBtn : t.createAccountBtn)}
              </button>
              <p class="text-center text-xs text-[#4B6159]">
                ${escapeHtml(t.authAlreadyHaveAccount)}
                <button type="button" data-switch-auth="login" class="font-bold text-[#0A5C44] hover:underline ml-1">
                  ${escapeHtml(t.authLoginHereBtn)}
                </button>
              </p>
            </form>
          `
              : mode === 'verify-email'
                ? `
            <form id="auth-verify-form" class="space-y-4">
              <div>
                <h2 class="font-display text-2xl font-extrabold">${escapeHtml(t.authVerifyTitle)}</h2>
                <p class="text-sm text-[#4B6159] mt-1">${escapeHtml(t.authVerifySubtitle)}</p>
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authEmailLabel)}</label>
                <input
                  type="email"
                  name="email"
                  required
                  value="${escapeHtml(st.authPendingEmail)}"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                  placeholder="citizen@example.com"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authVerificationCodeLabel)}</label>
                <input
                  type="text"
                  name="verification_code"
                  required
                  inputmode="numeric"
                  pattern="[0-9]{6}"
                  maxlength="6"
                  autocomplete="one-time-code"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm tracking-[0.3em]"
                  placeholder="000000"
                />
              </div>
              <button
                type="submit"
                ${st.authLoading ? 'disabled' : ''}
                class="w-full py-3 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white font-bold text-sm transition-colors disabled:opacity-50"
              >
                ${escapeHtml(st.authLoading ? t.authVerifyingBtn : t.authVerifySubmitBtn)}
              </button>
              <button
                type="button"
                id="auth-resend-verification"
                ${st.authLoading ? 'disabled' : ''}
                class="w-full text-center text-xs text-[#0A5C44] font-semibold hover:underline disabled:opacity-50"
              >
                ${escapeHtml(t.authResendVerificationBtn)}
              </button>
              <button type="button" data-switch-auth="login" class="w-full text-center text-xs text-[#4B6159] hover:underline">
                ${escapeHtml(t.authBackToLoginBtn)}
              </button>
            </form>
          `
                : mode === 'login'
                ? `
            <form id="auth-login-form" class="space-y-4">
              <div class="flex items-center gap-3">
                <div class="w-10 h-10 rounded-xl bg-[#0A5C44] text-white flex items-center justify-center">
                  ${iconSvg('shield', 'w-5 h-5')}
                </div>
                <div>
                  <h2 class="font-display text-2xl font-extrabold">${escapeHtml(t.authLoginTitle)}</h2>
                  <p class="text-xs text-[#4B6159]">${escapeHtml(t.authLoginSubtitle)}</p>
                </div>
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authEmailLabel)}</label>
                <input
                  type="email"
                  name="email"
                  required
                  value="${escapeHtml(st.authPendingEmail)}"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                  placeholder="citizen@example.com"
                />
              </div>
              <div>
                <div class="flex items-center justify-between mb-1">
                  <label class="text-xs font-semibold text-[#152922]">${escapeHtml(t.authPasswordLabel)}</label>
                  <button type="button" data-switch-auth="reset-password" class="text-xs font-semibold text-[#F25438] hover:underline">
                    ${escapeHtml(t.authForgotPasswordBtn)}
                  </button>
                </div>
                <input
                  type="password"
                  name="password"
                  required
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                  placeholder="********"
                />
              </div>
              <button
                type="submit"
                ${st.authLoading ? 'disabled' : ''}
                class="w-full py-3 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white font-bold text-sm transition-colors disabled:opacity-50"
              >
                ${escapeHtml(st.authLoading ? t.authSigningInBtn : t.authLoginSubmitBtn)}
              </button>
              <p class="text-center text-xs text-[#4B6159]">
                ${escapeHtml(t.authNewUserPrompt)}
                <button type="button" data-switch-auth="signup" class="font-bold text-[#0A5C44] hover:underline ml-1">
                  ${escapeHtml(t.authCreateAccountLink)}
                </button>
              </p>
            </form>
          `
                : !st.authResetRequested
                  ? `
            <form id="auth-reset-request-form" class="space-y-4">
              <div class="flex items-center gap-3">
                <div class="w-10 h-10 rounded-xl bg-[#FFD233] text-[#152922] flex items-center justify-center">
                  ${iconSvg('key-round', 'w-5 h-5')}
                </div>
                <div>
                  <h2 class="font-display text-2xl font-extrabold">${escapeHtml(t.authResetTitle)}</h2>
                  <p class="text-xs text-[#4B6159]">${escapeHtml(t.authResetSubtitle)}</p>
                </div>
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authRegisteredEmailLabel)}</label>
                <input
                  type="email"
                  name="email"
                  required
                  value="${escapeHtml(st.authPendingEmail)}"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                  placeholder="citizen@example.com"
                />
              </div>
              <button
                type="submit"
                ${st.authLoading ? 'disabled' : ''}
                class="w-full py-3 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white font-bold text-sm transition-colors disabled:opacity-50"
              >
                ${escapeHtml(st.authLoading ? t.authRequestingResetBtn : t.authRequestResetBtn)}
              </button>
              <button type="button" data-switch-auth="login" class="w-full text-center text-xs text-[#4B6159] hover:underline">
                ${escapeHtml(t.authBackToLoginBtn)}
              </button>
            </form>
          `
                  : `
            <form id="auth-reset-form" class="space-y-4">
              <div class="flex items-center gap-3">
                <div class="w-10 h-10 rounded-xl bg-[#FFD233] text-[#152922] flex items-center justify-center">
                  ${iconSvg('key-round', 'w-5 h-5')}
                </div>
                <div>
                  <h2 class="font-display text-2xl font-extrabold">${escapeHtml(t.authResetTitle)}</h2>
                  <p class="text-xs text-[#4B6159]">${escapeHtml(t.authResetCodeSentMsg)}</p>
                </div>
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authRegisteredEmailLabel)}</label>
                <input
                  type="email"
                  name="email"
                  required
                  value="${escapeHtml(st.authPendingEmail)}"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                  placeholder="citizen@example.com"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authVerificationCodeLabel)}</label>
                <input
                  type="text"
                  name="verification_code"
                  required
                  inputmode="numeric"
                  pattern="[0-9]{6}"
                  maxlength="6"
                  autocomplete="one-time-code"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm tracking-[0.3em]"
                  placeholder="000000"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authNewPasswordLabel)}</label>
                <input
                  type="password"
                  name="new_password"
                  required
                  minlength="8"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                  placeholder="********"
                />
              </div>
              <div>
                <label class="block text-xs font-semibold text-[#152922] mb-1">${escapeHtml(t.authConfirmNewPasswordLabel)}</label>
                <input
                  type="password"
                  name="confirm_password"
                  required
                  minlength="8"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-4 py-2.5 text-sm"
                  placeholder="********"
                />
              </div>
              <button
                type="submit"
                ${st.authLoading ? 'disabled' : ''}
                class="w-full py-3 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white font-bold text-sm transition-colors disabled:opacity-50"
              >
                ${escapeHtml(st.authLoading ? t.authUpdatingPasswordBtn : t.authResetSubmitBtn)}
              </button>
              <button
                type="button"
                id="auth-resend-reset-code"
                ${st.authLoading ? 'disabled' : ''}
                class="w-full text-center text-xs text-[#0A5C44] font-semibold hover:underline disabled:opacity-50"
              >
                ${escapeHtml(t.authResendResetCodeBtn)}
              </button>
              <button type="button" data-switch-auth="login" class="w-full text-center text-xs text-[#4B6159] hover:underline">
                ${escapeHtml(t.authBackToLoginBtn)}
              </button>
            </form>
          `
          }
        </div>
      </main>

      <footer class="max-w-6xl w-full mx-auto text-center text-xs text-[#C8E3D6]">
        ${escapeHtml(t.authFooterNote)}
      </footer>
    </div>
  `;
  restoreAuthForm(container, typed);

  container.querySelector('#auth-back-home')?.addEventListener('click', () => {
    setState({
      authError: '',
      authInfo: '',
      authPendingEmail: '',
      authResetRequested: false,
      view: 'landing',
    });
  });

  container.querySelector('#auth-lang-select')?.addEventListener('change', (e) => {
    handlers.onChangeLanguage(e.target.value);
  });

  container.querySelectorAll('[data-switch-auth]').forEach((btn) => {
    btn.addEventListener('click', () => {
      setState({
        authError: '',
        authInfo: '',
        authPendingEmail: '',
        authResetRequested: false,
        view: btn.dataset.switchAuth,
      });
    });
  });

  container.querySelector('#auth-signup-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const fullName = String(form.get('full_name') || '').trim();
    const email = String(form.get('email') || '').trim();
    const password = String(form.get('password') || '');
    const confirmPassword = String(form.get('confirm_password') || '');

    if (fullName.length < 2) {
      setState({ authError: 'Please enter your full name (at least 2 characters).', authInfo: '' });
      return;
    }
    if (!EMAIL_REGEX.test(email)) {
      setState({ authError: 'Please enter a valid email address.', authInfo: '' });
      return;
    }
    if (password.length < 8) {
      setState({ authError: 'Password must be at least 8 characters long.', authInfo: '' });
      return;
    }
    if (password !== confirmPassword) {
      setState({ authError: 'Password and Confirm Password do not match.', authInfo: '' });
      return;
    }
    if (authRequestInFlight) return;

    authRequestInFlight = true;
    setState({ authLoading: true, authError: '', authInfo: '' });
    try {
      const res = await api.register({
        full_name: fullName,
        email,
        password,
        confirm_password: confirmPassword,
        preferred_language: getState().language,
      });
      showEmailVerification(email, res.message || t.authVerifySubtitle);
    } catch (err) {
      const message = err.message || t.errorGeneric;
      // Waiting for verification, or the code email failed: the code screen can resend.
      if (
        err.code === 'email_unverified' ||
        err.code === 'email_delivery_failed' ||
        /could not deliver the requested authentication email/i.test(message)
      ) {
        showEmailVerification(email, message);
      } else {
        setState({ authLoading: false, authError: message });
      }
    } finally {
      authRequestInFlight = false;
    }
  });

  container.querySelector('#auth-verify-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const email = String(form.get('email') || '').trim();
    const verificationCode = String(form.get('verification_code') || '').trim();
    if (!EMAIL_REGEX.test(email) || !/^\d{6}$/.test(verificationCode)) {
      setState({ authError: t.authInvalidVerificationCodeMsg, authInfo: '' });
      return;
    }
    if (authRequestInFlight) return;

    authRequestInFlight = true;
    setState({ authLoading: true, authError: '', authInfo: '' });
    try {
      await api.verifyEmail({
        email,
        verification_code: verificationCode,
      });
      setState({
        authLoading: false,
        authError: '',
        authInfo: t.authVerifySuccessMsg,
        authPendingEmail: email,
        authResetRequested: false,
        view: 'login',
      });
    } catch (err) {
      setState({ authLoading: false, authError: err.message || t.errorGeneric });
    } finally {
      authRequestInFlight = false;
    }
  });

  container.querySelector('#auth-resend-verification')?.addEventListener('click', async () => {
    if (authRequestInFlight) return;
    const email = String(
      container.querySelector('#auth-verify-form input[name="email"]')?.value || ''
    ).trim();
    if (!EMAIL_REGEX.test(email)) {
      setState({ authError: 'Please enter a valid email address.', authInfo: '' });
      return;
    }
    authRequestInFlight = true;
    setState({ authLoading: true, authError: '', authInfo: '' });
    try {
      const res = await api.resendVerification({ email });
      setState({ authLoading: false, authInfo: res.message, authError: '' });
    } catch (err) {
      setState({ authLoading: false, authError: err.message || t.errorGeneric });
    } finally {
      authRequestInFlight = false;
    }
  });

  container.querySelector('#auth-login-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const email = String(form.get('email') || '').trim();
    const password = String(form.get('password') || '');

    if (!EMAIL_REGEX.test(email)) {
      setState({ authError: 'Please enter a valid email address.', authInfo: '' });
      return;
    }
    if (authRequestInFlight) return;

    authRequestInFlight = true;
    setState({ authLoading: true, authError: '', authInfo: '' });
    try {
      const res = await api.login({ email, password });
      setAuthToken(res.token);
      handlers.onAuthenticated(res.user, res.token);
    } catch (err) {
      const message = err.message || t.errorGeneric;
      if (err instanceof ApiError && err.status === 403) {
        showEmailVerification(email, message);
      } else {
        setState({ authLoading: false, authError: message });
      }
    } finally {
      authRequestInFlight = false;
    }
  });

  container.querySelector('#auth-reset-request-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const email = String(form.get('email') || '').trim();
    if (!EMAIL_REGEX.test(email)) {
      setState({ authError: 'Please enter a valid email address.', authInfo: '' });
      return;
    }
    if (authRequestInFlight) return;

    authRequestInFlight = true;
    setState({ authLoading: true, authError: '', authInfo: '' });
    try {
      const res = await api.requestPasswordReset({ email });
      setState({
        authLoading: false,
        authError: '',
        authInfo: res.message || t.authResetCodeSentMsg,
        authPendingEmail: email,
        authResetRequested: true,
      });
    } catch (err) {
      setState({ authLoading: false, authError: err.message || t.errorGeneric });
    } finally {
      authRequestInFlight = false;
    }
  });

  container.querySelector('#auth-resend-reset-code')?.addEventListener('click', async () => {
    if (authRequestInFlight) return;
    const email = String(
      container.querySelector('#auth-reset-form input[name="email"]')?.value || ''
    ).trim();
    if (!EMAIL_REGEX.test(email)) {
      setState({ authError: 'Please enter a valid email address.', authInfo: '' });
      return;
    }
    authRequestInFlight = true;
    setState({ authLoading: true, authError: '', authInfo: '' });
    try {
      const res = await api.requestPasswordReset({ email });
      setState({ authLoading: false, authInfo: res.message, authError: '' });
    } catch (err) {
      setState({ authLoading: false, authError: err.message || t.errorGeneric });
    } finally {
      authRequestInFlight = false;
    }
  });

  container.querySelector('#auth-reset-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const email = String(form.get('email') || '').trim();
    const verificationCode = String(form.get('verification_code') || '').trim();
    const newPassword = String(form.get('new_password') || '');
    const confirmPassword = String(form.get('confirm_password') || '');

    if (!EMAIL_REGEX.test(email)) {
      setState({ authError: 'Please enter a valid email address.', authInfo: '' });
      return;
    }
    if (newPassword.length < 8) {
      setState({ authError: 'New password must be at least 8 characters long.', authInfo: '' });
      return;
    }
    if (!/^\d{6}$/.test(verificationCode)) {
      setState({ authError: t.authInvalidVerificationCodeMsg, authInfo: '' });
      return;
    }
    if (newPassword !== confirmPassword) {
      setState({ authError: 'New password and confirmation do not match.', authInfo: '' });
      return;
    }
    if (authRequestInFlight) return;

    authRequestInFlight = true;
    setState({ authLoading: true, authError: '', authInfo: '' });
    try {
      const res = await api.resetPassword({
        email,
        verification_code: verificationCode,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      setState({
        authLoading: false,
        authInfo: res.message,
        authError: '',
        view: 'login',
        authPendingEmail: '',
        authResetRequested: false,
      });
    } catch (err) {
      setState({ authLoading: false, authError: err.message || t.errorGeneric });
    } finally {
      authRequestInFlight = false;
    }
  });
}

/**
 * "Notify me by" choices shared by the Reminders form and the analysis "Remind me" form.
 * Browser push is offered only when the server has VAPID keys configured.
 */
import { escapeHtml } from '../utils/dom.js';

const CHANNELS = [
  ['in_app', 'inAppNotificationsLabel'],
  ['email', 'emailNotificationsLabel'],
  ['browser_push', 'browserPushNotificationsLabel'],
];

export function renderChannelChoices(channels, pushConfigured, t) {
  const choices = CHANNELS.map(([name, labelKey]) => {
    const unavailable = name === 'browser_push' && !pushConfigured;
    const checked = Boolean(channels?.[name]) && !unavailable;
    return `
      <label class="inline-flex items-center gap-2 text-sm ${unavailable ? 'text-[#4B6159]/60' : 'text-[#152922]'}">
        <input
          type="checkbox"
          name="channel_${name}"
          ${checked ? 'checked' : ''}
          ${unavailable ? 'disabled' : ''}
          class="accent-[#0A5C44]"
        />
        ${escapeHtml(t[labelKey])}
      </label>`;
  }).join('');
  return `
    <fieldset class="space-y-1.5">
      <legend class="block text-xs font-semibold mb-1">${escapeHtml(t.notifyViaLabel)}</legend>
      <div class="flex flex-wrap gap-x-5 gap-y-2">${choices}</div>
      ${pushConfigured ? '' : `<p class="text-[11px] text-[#4B6159]">${escapeHtml(t.browserPushUnavailable)}</p>`}
    </fieldset>`;
}

export function readChannelChoices(formData) {
  return Object.fromEntries(CHANNELS.map(([name]) => [name, formData.has(`channel_${name}`)]));
}

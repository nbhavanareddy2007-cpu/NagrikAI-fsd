import { SUPPORTED_LANGUAGES, UI_TRANSLATIONS } from '../i18n.js';
import { api } from '../api.js';
import { escapeHtml, iconSvg, safeUrl } from '../utils/dom.js';
import { mountVoiceAssistant } from './voiceAssistant.js';
import { readChannelChoices, renderChannelChoices } from './reminderChannels.js';

const checklistProgressMap = new Map();
const ACTIONABLE_DEADLINE_TYPES = new Set([
  'application_deadline',
  'payment_deadline',
  'submission_deadline',
  'response_deadline',
  'appeal_deadline',
  'compliance_deadline',
  'renewal_deadline',
  'exam_registration_deadline',
]);

export function renderAnalysisResult(
  container,
  {
    analysis,
    reminders = [],
    defaultChannels = { in_app: true, email: true, browser_push: false },
    pushConfigured = false,
    translating = false,
    autoPlayVoice = false,
    onLanguageSwitch,
    onConfirmStateMismatch,
    onReminderCreated,
    onOpenReminders,
  }
) {
  if (!container || !analysis) return;
  const t = UI_TRANSLATIONS[analysis.language] || UI_TRANSLATIONS.English;
  const analysisKey = analysis.analysis_id || 'temp';
  if (!checklistProgressMap.has(analysisKey)) {
    checklistProgressMap.set(analysisKey, {});
  }
  const checkedMap = checklistProgressMap.get(analysisKey);

  const mountVoice = (autoPlayOnMount) => {
    const voiceSlot = container.querySelector('#ar-voice-slot');
    if (voiceSlot) {
      mountVoiceAssistant(voiceSlot, {
        analysis,
        language: analysis.language,
        autoPlayOnMount,
      });
    }
  };

  let activeReminderDate = null;
  let remSuccessMsg = '';
  let remErrorMsg = '';
  let remSaving = false;

  const paint = (shouldAutoPlay) => {
    // 1. State Mismatch Confirmation Gate
    if (analysis.state_mismatch) {
      container.innerHTML = `
        <div class="rounded-3xl bg-white border border-[#152922]/15 p-6 sm:p-8 space-y-5">
          <div class="flex items-start gap-4">
            <div class="w-11 h-11 rounded-2xl bg-[#FFD233] text-[#152922] flex items-center justify-center shrink-0">
              ${iconSvg('alert-triangle', 'w-6 h-6')}
            </div>
            <div class="space-y-2">
              <p class="text-xs font-semibold uppercase tracking-wider text-[#F25438]">
                ${escapeHtml(t.stateMismatchHeading)}
              </p>
              <h3 class="font-display text-2xl font-bold text-[#152922]">
                ${escapeHtml(t.documentOriginLabel)}: ${escapeHtml(analysis.detected_state)} (${escapeHtml(
                  t.youSelectedLabel
                )}: ${escapeHtml(t.stateNames[analysis.selected_state] || analysis.selected_state)})
              </h3>
              <p class="text-sm text-[#4B6159] leading-relaxed">
                ${escapeHtml(analysis.state_mismatch_message)}
              </p>
              <p class="text-xs text-[#4B6159]">${escapeHtml(t.stateMismatchHint)}</p>
            </div>
          </div>

          ${
            onConfirmStateMismatch
              ? `
            <div class="flex flex-wrap gap-3 pt-2">
              <button
                type="button"
                id="ar-switch-state-btn"
                class="px-5 py-2.5 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white text-sm font-semibold transition-colors"
              >
                ${escapeHtml(t.switchAndAnalyzeBtn)} (${escapeHtml(analysis.detected_state)})
              </button>
            </div>
          `
              : ''
          }
          <div id="ar-voice-slot" class="pt-4"></div>
        </div>
      `;

      container.querySelector('#ar-switch-state-btn')?.addEventListener('click', () => {
        if (onConfirmStateMismatch) onConfirmStateMismatch(analysis.detected_state);
      });
      mountVoice(shouldAutoPlay);
      return;
    }

    // 2. Non-Relevant / Unreadable Short Classification Card
    if (!analysis.is_project_relevant) {
      container.innerHTML = `
        <div class="space-y-5">
          <div class="rounded-3xl bg-white border border-[#152922]/15 p-6 sm:p-8 space-y-4">
            <div class="flex flex-wrap items-center justify-between gap-3">
              <div class="flex items-center gap-3">
                <div class="w-10 h-10 rounded-xl bg-[#FBF6E6] border border-[#152922]/15 text-[#F25438] flex items-center justify-center">
                  ${iconSvg('file-warning', 'w-5 h-5')}
                </div>
                <div>
                  <p class="text-xs text-[#4B6159]">
                    ${escapeHtml(analysis.ocr_confidence_note || t.ocrCompleteLabel)}
                  </p>
                  <h3 class="font-display text-xl font-bold text-[#152922]">
                    ${escapeHtml(t.docTypeLabel)}: ${escapeHtml(
                      analysis.document_type || analysis.classification
                    )}
                  </h3>
                </div>
              </div>

              ${
                analysis.analysis_id
                  ? `
                <div class="flex items-center gap-2">
                  <span class="text-xs text-[#4B6159]">${escapeHtml(t.outputLanguageLabel)}:</span>
                  <select
                    id="ar-nonrel-lang-select"
                    ${translating ? 'disabled' : ''}
                    class="rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3 py-1.5 text-sm font-medium text-[#152922]"
                  >
                    ${SUPPORTED_LANGUAGES.map(
                      (lang) => `
                      <option value="${escapeHtml(lang)}" ${
                        analysis.language === lang ? 'selected' : ''
                      }>
                        ${escapeHtml(t.languageNames[lang])}
                      </option>
                    `
                    ).join('')}
                  </select>
                </div>
              `
                  : ''
              }
            </div>

            <div class="rounded-2xl bg-[#FBF6E6] p-5 text-[#152922] text-base leading-relaxed">
              ${escapeHtml(analysis.short_classification_message)}
            </div>

            ${
              Array.isArray(analysis.uncertainties) && analysis.uncertainties.length > 0
                ? `<div class="text-xs text-[#4B6159] space-y-1">
                    ${analysis.uncertainties.map((u) => `<p>• ${escapeHtml(u)}</p>`).join('')}
                  </div>`
                : ''
            }
            <div id="ar-voice-slot" class="pt-4"></div>
          </div>
        </div>
      `;

      container.querySelector('#ar-nonrel-lang-select')?.addEventListener('change', (e) => {
        if (onLanguageSwitch) void onLanguageSwitch(e.target.value);
      });
      mountVoice(shouldAutoPlay);
      return;
    }

    // 3. Full 11-Section Structured Analysis
    const autoReminders = Array.isArray(analysis.auto_created_reminders)
      ? analysis.auto_created_reminders
      : [];
    const importantDetails = Array.isArray(analysis.important_details)
      ? analysis.important_details
      : [];
    const importantDates = Array.isArray(analysis.important_dates)
      ? analysis.important_dates
      : [];
    const actionableDates = importantDates.filter(
      (date) =>
        date.is_actionable_deadline === true &&
        ACTIONABLE_DEADLINE_TYPES.has(date.date_type) &&
        Boolean(date.normalized_date)
    );
    const requiredActions = Array.isArray(analysis.required_actions)
      ? analysis.required_actions
      : [];
    const checklist = Array.isArray(analysis.checklist) ? analysis.checklist : [];
    const requiredDocs = Array.isArray(analysis.required_documents)
      ? analysis.required_documents
      : [];
    const verificationGuidance = Array.isArray(analysis.verification_guidance)
      ? analysis.verification_guidance
      : [];
    const officialMatches = Array.isArray(analysis.official_source_matches)
      ? analysis.official_source_matches
      : [];
    const relatedSchemes = Array.isArray(analysis.related_schemes)
      ? analysis.related_schemes
      : [];
    const uncertainties = Array.isArray(analysis.uncertainties) ? analysis.uncertainties : [];

    container.innerHTML = `
      <div class="space-y-6">
        <!-- 01. Identification Header & Language Switcher -->
        <div class="rounded-3xl bg-white border border-[#152922]/12 p-6 sm:p-8">
          <div class="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
            <div class="space-y-1.5">
              <div class="flex flex-wrap items-center gap-2 text-xs text-[#4B6159]">
                <span class="font-semibold text-[#0A5C44]">
                  ${escapeHtml(analysis.document_category || analysis.classification)}
                </span>
                <span aria-hidden="true">·</span>
                <span>
                  ${escapeHtml(
                    analysis.detected_state || t.stateNames[analysis.selected_state] || analysis.selected_state
                  )}
                </span>
                <span aria-hidden="true">·</span>
                <span>${escapeHtml(analysis.issuing_authority)}</span>
              </div>
              <h2 class="font-display text-2xl sm:text-3xl font-bold text-[#152922]">
                ${escapeHtml(analysis.document_label || analysis.document_type)}
              </h2>
              <p class="text-xs text-[#4B6159]">${escapeHtml(analysis.ocr_confidence_note)}</p>
            </div>

            <div class="flex items-center gap-2 shrink-0">
              ${iconSvg('globe', 'w-4 h-4 text-[#0A5C44]')}
              <label for="analysis-lang-select" class="text-xs font-medium text-[#4B6159]">
                ${escapeHtml(t.outputLanguageLabel)}:
              </label>
              <select
                id="analysis-lang-select"
                ${translating || !analysis.analysis_id ? 'disabled' : ''}
                class="rounded-xl border border-[#152922]/20 bg-[#FBF6E6] px-3 py-2 text-sm font-semibold text-[#152922] focus:outline-none focus:border-[#0A5C44]"
              >
                ${SUPPORTED_LANGUAGES.map(
                  (lang) => `
                  <option value="${escapeHtml(lang)}" ${
                    analysis.language === lang ? 'selected' : ''
                  }>
                    ${escapeHtml(t.languageNames[lang])}
                  </option>
                `
                ).join('')}
              </select>
              ${
                translating
                  ? `<span class="text-xs text-[#F25438] font-medium">${escapeHtml(t.translatingLabel)}</span>`
                  : ''
              }
            </div>
          </div>

          <div class="mt-6 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 pt-6 border-t border-[#152922]/10">
            <div>
              <p class="text-xs text-[#4B6159]">${escapeHtml(t.docTypeLabel)}</p>
              <p class="text-sm font-semibold text-[#152922] mt-0.5">${escapeHtml(analysis.document_type)}</p>
            </div>
            <div>
              <p class="text-xs text-[#4B6159]">${escapeHtml(t.issuingAuthorityLabel)}</p>
              <p class="text-sm font-semibold text-[#152922] mt-0.5">${escapeHtml(analysis.issuing_authority)}</p>
            </div>
            <div>
              <p class="text-xs text-[#4B6159]">${escapeHtml(t.departmentLabel)}</p>
              <p class="text-sm font-semibold text-[#152922] mt-0.5">${escapeHtml(analysis.issuing_department)}</p>
            </div>
            <div>
              <p class="text-xs text-[#4B6159]">${escapeHtml(t.jurisdictionStateLabel)}</p>
              <p class="text-sm font-semibold text-[#152922] mt-0.5">
                ${escapeHtml(
                  analysis.detected_state && analysis.detected_state !== 'Unknown'
                    ? analysis.detected_state
                    : t.stateNames[analysis.selected_state] || analysis.selected_state
                )}
              </p>
            </div>
          </div>
        </div>

        <!-- Auto-Created Deadline Reminders Banner -->
        ${
          autoReminders.length > 0
            ? `
          <div class="rounded-3xl bg-[#FFD233] text-[#152922] p-5 sm:p-6 flex flex-col md:flex-row md:items-center md:justify-between gap-4 border border-[#152922]/15">
            <div class="flex items-start gap-3">
              <div class="w-10 h-10 rounded-xl bg-[#0A5C44] text-white flex items-center justify-center shrink-0">
                ${iconSvg('bell-ring', 'w-5 h-5')}
              </div>
              <div class="space-y-1">
                <h3 class="font-display text-base sm:text-lg font-extrabold">
                  ${escapeHtml(t.autoRemindersBannerTitle)} (${autoReminders.length})
                </h3>
                <p class="text-xs sm:text-sm text-[#152922]/85">${escapeHtml(t.autoRemindersBannerDesc)}</p>
                <div class="flex flex-wrap gap-2 pt-1">
                  ${autoReminders
                    .map(
                      (rem) => `
                    <span class="inline-flex items-center gap-1.5 rounded-xl bg-white/80 px-3 py-1 text-xs font-semibold text-[#152922] font-mono-tabular">
                      ${iconSvg('calendar', 'w-3.5 h-3.5 text-[#0A5C44]')}
                      ${escapeHtml(rem.deadline_date)}
                    </span>
                  `
                    )
                    .join('')}
                </div>
              </div>
            </div>

            ${
              onOpenReminders
                ? `
              <button
                type="button"
                id="ar-open-reminders-btn"
                class="px-5 py-2.5 rounded-full bg-[#0A5C44] hover:bg-[#074734] text-white text-xs sm:text-sm font-bold transition-colors whitespace-nowrap shrink-0"
              >
                ${escapeHtml(t.viewRemindersBtn)}
              </button>
            `
                : ''
            }
          </div>
        `
            : ''
        }

        <!-- Voice Assistant Slot -->
        <div id="ar-voice-slot"></div>

        <!-- 02, 03, 06 -->
        <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-3">
            <h3 class="font-display text-lg font-bold text-[#152922]">${escapeHtml(t.sec2Title)}</h3>
            <p class="text-sm text-[#152922] leading-relaxed">${escapeHtml(analysis.summary)}</p>
            ${
              analysis.purpose
                ? `<p class="text-sm text-[#4B6159] leading-relaxed pt-2 border-t border-[#152922]/10">
                    <strong class="text-[#152922]">${escapeHtml(t.purposeLabel)}:</strong> ${escapeHtml(analysis.purpose)}
                  </p>`
                : ''
            }
          </section>

          <section class="rounded-3xl bg-[#0A5C44] text-white p-6 space-y-3">
            <h3 class="font-display text-lg font-bold">${escapeHtml(t.sec3Title)}</h3>
            <p class="text-sm text-[#E7F4EE] leading-relaxed">${escapeHtml(analysis.why_received)}</p>
            <div class="pt-3 border-t border-white/15">
              <h4 class="text-xs font-semibold uppercase tracking-wider text-[#FFD233]">
                ${escapeHtml(t.sec6Title)}
              </h4>
              <p class="text-sm text-white/95 leading-relaxed mt-1">${escapeHtml(analysis.what_it_means)}</p>
            </div>
          </section>
        </div>

        <!-- 04 & 05 -->
        <div class="grid grid-cols-1 lg:grid-cols-12 gap-6">
          <section class="lg:col-span-7 rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-4">
            <h3 class="font-display text-lg font-bold text-[#152922]">${escapeHtml(t.sec4Title)}</h3>
            ${
              importantDetails.length > 0
                ? `<div class="divide-y divide-[#152922]/10">
                    ${importantDetails
                      .map(
                        (item) => `
                      <div class="py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1">
                        <div>
                          <p class="text-xs text-[#4B6159]">
                            ${escapeHtml(item.label)} ·
                            <span class="font-medium text-[#0A5C44]">
                              ${escapeHtml(
                                item.source_type === 'AI Explanation'
                                  ? t.aiExplanationLabel
                                  : t.documentFactLabel
                              )}
                            </span>
                          </p>
                          <p class="text-sm font-semibold text-[#152922] font-mono-tabular mt-0.5">
                            ${escapeHtml(item.value)}
                          </p>
                        </div>
                      </div>
                    `
                      )
                      .join('')}
                  </div>`
                : `<p class="text-sm text-[#4B6159]">${escapeHtml(t.noStructuredDetails)}</p>`
            }
          </section>

          <section class="lg:col-span-5 rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-4">
            <div class="flex items-center justify-between">
              <h3 class="font-display text-lg font-bold text-[#152922]">${escapeHtml(t.sec5Title)}</h3>
              ${iconSvg('calendar', 'w-5 h-5 text-[#F25438]')}
            </div>

            ${
              remSuccessMsg
                ? `<div class="rounded-xl bg-[#0A5C44]/10 text-[#0A5C44] px-3.5 py-2.5 text-xs font-semibold">
                    ${escapeHtml(remSuccessMsg)}
                  </div>`
                : ''
            }

            ${
              importantDates.length > 0
                ? `<div class="space-y-3">
                    ${importantDates
                      .map(
                        (dt, idx) => {
                          const isActionable =
                            dt.is_actionable_deadline === true &&
                            ACTIONABLE_DEADLINE_TYPES.has(dt.date_type) &&
                            Boolean(dt.normalized_date);
                          // Auto-created ones, plus any the user saved (the backend allows one per date).
                          const hasReminder =
                            autoReminders.some((reminder) => reminder.source_date_index === idx) ||
                            (Array.isArray(reminders) ? reminders : []).some(
                              (reminder) =>
                                reminder.analysis_id === analysis.analysis_id &&
                                reminder.source_date_index === idx
                            );
                          const statusLabel = isActionable
                            ? t.actionableDeadlineLabel
                            : dt.date_type === 'uncertain_date'
                              ? t.uncertainDateLabel
                              : t.ordinaryDateLabel;
                          return `
                      <div class="rounded-2xl bg-[#FBF6E6] p-4 flex items-start justify-between gap-3">
                        <div class="min-w-0">
                          <p class="text-[11px] font-semibold ${
                            isActionable ? 'text-[#0A5C44]' : 'text-[#8A5A00]'
                          }">${escapeHtml(statusLabel)}</p>
                          <p class="text-sm font-bold text-[#152922]">${escapeHtml(dt.label)}</p>
                          <p class="text-sm font-mono-tabular text-[#F25438] font-semibold mt-0.5">
                            ${escapeHtml(dt.date_text)}
                          </p>
                          ${
                            dt.surrounding_context
                              ? `<p class="text-xs text-[#4B6159] mt-2"><strong>${escapeHtml(
                                  t.dateContextLabel
                                )}:</strong> ${escapeHtml(dt.surrounding_context)}</p>`
                              : ''
                          }
                          ${
                            isActionable &&
                            (dt.associated_action_localized || dt.associated_action)
                              ? `<p class="text-xs text-[#152922] mt-1"><strong>${escapeHtml(
                                  t.actionDueLabel
                                )}:</strong> ${escapeHtml(
                                  dt.associated_action_localized || dt.associated_action
                                )}</p>`
                              : ''
                          }
                          ${
                            dt.explanation
                              ? `<p class="text-xs text-[#4B6159] mt-1">${escapeHtml(dt.explanation)}</p>`
                              : ''
                          }
                        </div>
                        ${
                          isActionable && hasReminder
                            ? `<span class="inline-flex items-center gap-1 px-3 py-1.5 rounded-full bg-[#0A5C44]/10 text-[#0A5C44] text-xs font-semibold whitespace-nowrap shrink-0">
                                ${iconSvg('check-circle', 'w-3.5 h-3.5')}
                                ${escapeHtml(t.reminderSavedMsg)}
                              </span>`
                            : ''
                        }
                        ${
                          isActionable && !hasReminder
                            ? `<button
                                type="button"
                                data-remind-idx="${idx}"
                                class="inline-flex items-center gap-1 px-3 py-1.5 rounded-full bg-[#0A5C44] hover:bg-[#074734] text-white text-xs font-semibold transition-colors whitespace-nowrap shrink-0"
                              >
                                ${iconSvg('bell-plus', 'w-3.5 h-3.5')}
                                ${escapeHtml(t.remindMeBtn)}
                              </button>`
                            : ''
                        }
                      </div>
                    `;
                        }
                      )
                      .join('')}
                  </div>`
                : ''
            }

            ${
              actionableDates.length === 0
                ? `<p class="text-sm text-[#4B6159]">${escapeHtml(t.noActionableDeadlineMsg)}</p>`
                : ''
            }

            ${
              activeReminderDate
                ? `
              <form id="ar-inline-reminder-form" class="rounded-2xl border border-[#0A5C44]/30 bg-[#FBF6E6] p-4 space-y-3">
                <p class="text-xs font-bold text-[#0A5C44]">${escapeHtml(t.scheduleReminderTitle)}</p>
                <input
                  type="text"
                  name="title"
                  required
                  value="${escapeHtml(`${analysis.document_label || analysis.document_type}: ${activeReminderDate.label}`)}"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-3 py-2 text-sm text-[#152922]"
                  placeholder="${escapeHtml(t.reminderTitlePlaceholder)}"
                />
                <select
                  id="ar-rem-offset"
                  name="offset_type"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-3 py-2 text-sm text-[#152922]"
                >
                  <option value="same_day">${escapeHtml(t.offsetSameDay)}</option>
                  <option value="one_day_before" selected>${escapeHtml(t.offsetOneDay)}</option>
                  <option value="three_days_before">${escapeHtml(t.offsetThreeDays)}</option>
                  <option value="seven_days_before">${escapeHtml(t.offsetSevenDays)}</option>
                  <option value="custom">${escapeHtml(t.offsetCustom)}</option>
                </select>
                <input
                  id="ar-rem-custom-dt"
                  name="custom_datetime"
                  type="datetime-local"
                  class="hidden w-full rounded-xl border border-[#152922]/20 bg-white px-3 py-2 text-sm text-[#152922]"
                />
                <textarea
                  rows="2"
                  name="notes"
                  class="w-full rounded-xl border border-[#152922]/20 bg-white px-3 py-2 text-xs text-[#152922]"
                  placeholder="${escapeHtml(t.notesPlaceholder)}"
                >${escapeHtml(`${activeReminderDate.label} (${activeReminderDate.date_text})`)}</textarea>
                ${renderChannelChoices(defaultChannels, pushConfigured, t)}
                ${remErrorMsg ? `<p class="text-xs text-[#F25438]">${escapeHtml(remErrorMsg)}</p>` : ''}
                <div class="flex items-center gap-2">
                  <button
                    type="submit"
                    ${remSaving ? 'disabled' : ''}
                    class="px-4 py-1.5 rounded-full bg-[#F25438] text-white text-xs font-semibold"
                  >
                    ${escapeHtml(remSaving ? t.savingBtn : t.saveReminderBtn)}
                  </button>
                  <button
                    type="button"
                    id="ar-rem-cancel-btn"
                    class="px-3 py-1.5 rounded-full text-xs text-[#4B6159] hover:text-[#152922]"
                  >
                    ${escapeHtml(t.cancelBtn)}
                  </button>
                </div>
              </form>
            `
                : ''
            }
          </section>
        </div>

        <!-- 07, 08, 09 -->
        <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-3">
            <h3 class="font-display text-lg font-bold text-[#152922]">${escapeHtml(t.sec7Title)}</h3>
            ${
              requiredActions.length > 0
                ? `<ol class="space-y-2 text-sm text-[#152922] list-decimal list-inside">
                    ${requiredActions
                      .map((act) => `<li class="leading-relaxed">${escapeHtml(act)}</li>`)
                      .join('')}
                  </ol>`
                : `<p class="text-sm text-[#4B6159]">${escapeHtml(t.noActionsSpecified)}</p>`
            }

            ${
              checklist.length > 0
                ? `
              <div class="pt-3 border-t border-[#152922]/10 space-y-2">
                <p class="text-xs font-semibold text-[#4B6159]">${escapeHtml(t.actionChecklistLabel)}</p>
                ${checklist
                  .map(
                    (item, idx) => `
                  <label class="flex items-start gap-2.5 text-sm text-[#152922] cursor-pointer">
                    <input
                      type="checkbox"
                      data-checklist-idx="${idx}"
                      ${checkedMap[idx] ? 'checked' : ''}
                      class="mt-1 accent-[#0A5C44]"
                    />
                    <span class="${checkedMap[idx] ? 'line-through text-[#4B6159]' : ''}">
                      ${escapeHtml(item)}
                    </span>
                  </label>
                `
                  )
                  .join('')}
              </div>
            `
                : ''
            }
          </section>

          <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-3">
            <h3 class="font-display text-lg font-bold text-[#152922]">${escapeHtml(t.sec8Title)}</h3>
            ${
              requiredDocs.length > 0
                ? `<ul class="space-y-2 text-sm text-[#152922]">
                    ${requiredDocs
                      .map(
                        (doc) => `
                      <li class="flex items-start gap-2">
                        ${iconSvg('check-circle', 'w-4 h-4 text-[#0A5C44] shrink-0 mt-0.5')}
                        <span>${escapeHtml(doc)}</span>
                      </li>
                    `
                      )
                      .join('')}
                  </ul>`
                : `<p class="text-sm text-[#4B6159]">${escapeHtml(t.notMentionedDoc)}</p>`
            }
          </section>

          <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 space-y-3">
            <h3 class="font-display text-lg font-bold text-[#152922]">${escapeHtml(t.sec9Title)}</h3>
            <p class="text-sm text-[#152922] leading-relaxed">
              ${escapeHtml(analysis.validity_information || t.notMentionedDoc)}
            </p>
            ${
              verificationGuidance.length > 0
                ? `<div class="pt-3 border-t border-[#152922]/10 space-y-1.5">
                    <p class="text-xs font-semibold text-[#4B6159]">${escapeHtml(t.verificationStepsLabel)}</p>
                    ${verificationGuidance
                      .map((g) => `<p class="text-xs text-[#152922]">• ${escapeHtml(g)}</p>`)
                      .join('')}
                  </div>`
                : ''
            }
          </section>
        </div>

        <!-- 10. Official Verification & Website Links -->
        <section class="rounded-3xl bg-white border border-[#152922]/12 p-6 sm:p-8 space-y-4">
          <div class="flex items-center justify-between gap-4">
            <div>
              <h3 class="font-display text-xl font-bold text-[#152922]">${escapeHtml(t.sec10Title)}</h3>
              <p class="text-xs text-[#4B6159] mt-1">${escapeHtml(analysis.official_source_note)}</p>
            </div>
            ${iconSvg('shield-check', 'w-6 h-6 text-[#0A5C44] shrink-0')}
          </div>

          ${
            officialMatches.length > 0
              ? `<div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                  ${officialMatches
                    .map(
                      (src) => `
                    <div class="rounded-2xl bg-[#FBF6E6] p-5 space-y-2.5">
                      <div class="flex items-start justify-between gap-2">
                        <div>
                          <h4 class="font-display text-base font-bold text-[#152922]">
                            ${escapeHtml(src.website_name)}
                          </h4>
                          <p class="text-xs text-[#4B6159]">${escapeHtml(src.department_name)}</p>
                        </div>
                        <a
                          href="${safeUrl(src.verified_url)}"
                          target="_blank"
                          rel="noopener noreferrer"
                          class="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white text-xs font-semibold transition-colors whitespace-nowrap shrink-0"
                        >
                          ${escapeHtml(t.visitPortalBtn)}
                          ${iconSvg('external-link', 'w-3.5 h-3.5')}
                        </a>
                      </div>
                      <p class="text-xs font-mono-tabular text-[#0A5C44] break-all">
                        ${escapeHtml(src.verified_url)}
                      </p>
                      <p class="text-xs text-[#152922]">
                        <strong>${escapeHtml(t.whyRelevantLabel)}:</strong> ${escapeHtml(src.why_relevant)}
                      </p>
                      <p class="text-xs text-[#4B6159]">
                        <strong>${escapeHtml(t.whatToVerifyLabel)}:</strong> ${escapeHtml(src.what_to_verify)}
                      </p>
                      <p class="text-[11px] text-[#4B6159]">
                        ${escapeHtml(t.lastVerifiedLabel)}: ${escapeHtml(src.last_verified_date)}
                      </p>
                    </div>
                  `
                    )
                    .join('')}
                </div>`
              : `<div class="rounded-2xl bg-[#FBF6E6] p-4 text-sm text-[#152922]">
                  ${escapeHtml(analysis.official_source_note || t.noOfficialSourceFallback)}
                </div>`
          }

          ${
            relatedSchemes.length > 0
              ? `<div class="pt-4 border-t border-[#152922]/10 space-y-3">
                  <h4 class="font-display text-base font-bold text-[#152922]">
                    ${escapeHtml(t.relatedSchemesTitle)}
                  </h4>
                  <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                    ${relatedSchemes
                      .map(
                        (sch) => `
                      <div class="rounded-2xl border border-[#152922]/15 p-4 space-y-2">
                        <div class="flex items-start justify-between gap-2">
                          <div>
                            <p class="text-xs text-[#0A5C44] font-semibold">
                              ${escapeHtml(sch.responsible_department)}
                            </p>
                            <h5 class="font-display text-sm font-bold text-[#152922]">
                              ${escapeHtml(sch.scheme_name)}
                            </h5>
                          </div>
                          <a
                            href="${safeUrl(sch.official_application_url)}"
                            target="_blank"
                            rel="noopener noreferrer"
                            class="inline-flex items-center gap-1 text-xs font-semibold text-[#F25438] hover:underline whitespace-nowrap shrink-0"
                          >
                            ${escapeHtml(t.officialSiteBtn)}
                            ${iconSvg('external-link', 'w-3 h-3')}
                          </a>
                        </div>
                        <p class="text-xs text-[#4B6159]">${escapeHtml(sch.eligibility_conditions)}</p>
                        <p class="text-xs text-[#152922]">
                          <strong>${escapeHtml(t.benefitsLabel)}:</strong> ${escapeHtml(sch.benefits)}
                        </p>
                        <p class="text-[11px] text-[#4B6159]">
                          ${escapeHtml(t.sourceLabel)}: ${escapeHtml(sch.official_source)} · ${escapeHtml(sch.last_verified_date)}
                        </p>
                      </div>
                    `
                      )
                      .join('')}
                  </div>
                </div>`
              : ''
          }
        </section>

        <!-- 11. Caution & Uncertainties -->
        <section class="rounded-2xl bg-[#F4EDD8] border border-[#152922]/10 p-5 flex items-start gap-3">
          ${iconSvg('info', 'w-5 h-5 text-[#0A5C44] shrink-0 mt-0.5')}
          <div class="space-y-1.5 text-xs text-[#152922] leading-relaxed">
            <p class="font-bold">${escapeHtml(t.sec11Title)}</p>
            <p>${escapeHtml(analysis.disclaimer)}</p>
            ${
              uncertainties.length > 0
                ? `<p class="text-[#4B6159]">
                    <strong>${escapeHtml(t.notesUncertaintiesLabel)}:</strong> ${escapeHtml(uncertainties.join(' '))}
                  </p>`
                : ''
            }
          </div>
        </section>
      </div>
    `;

    mountVoice(shouldAutoPlay);

    container.querySelector('#analysis-lang-select')?.addEventListener('change', (e) => {
      if (onLanguageSwitch) void onLanguageSwitch(e.target.value);
    });

    container.querySelector('#ar-open-reminders-btn')?.addEventListener('click', () => {
      if (onOpenReminders) onOpenReminders();
    });

    container.querySelectorAll('[data-checklist-idx]').forEach((cb) => {
      cb.addEventListener('change', (e) => {
        const idx = Number(e.target.dataset.checklistIdx);
        checkedMap[idx] = Boolean(e.target.checked);
        const span = e.target.nextElementSibling;
        if (span) {
          span.className = checkedMap[idx] ? 'line-through text-[#4B6159]' : '';
        }
      });
    });

    container.querySelectorAll('[data-remind-idx]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.dataset.remindIdx);
        const date = importantDates[idx];
        activeReminderDate =
          date &&
          date.is_actionable_deadline === true &&
          ACTIONABLE_DEADLINE_TYPES.has(date.date_type) &&
          date.normalized_date
            ? { ...date, date_index: idx }
            : null;
        remSuccessMsg = '';
        remErrorMsg = '';
        paint(false);
      });
    });

    const offsetSelect = container.querySelector('#ar-rem-offset');
    const customDtInput = container.querySelector('#ar-rem-custom-dt');
    offsetSelect?.addEventListener('change', () => {
      if (!customDtInput) return;
      if (offsetSelect.value === 'custom') {
        customDtInput.classList.remove('hidden');
        customDtInput.required = true;
      } else {
        customDtInput.classList.add('hidden');
        customDtInput.required = false;
      }
    });

    container.querySelector('#ar-rem-cancel-btn')?.addEventListener('click', () => {
      activeReminderDate = null;
      paint(false);
    });

    container.querySelector('#ar-inline-reminder-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (
        !activeReminderDate ||
        !activeReminderDate.normalized_date ||
        !activeReminderDate.is_actionable_deadline ||
        !ACTIONABLE_DEADLINE_TYPES.has(activeReminderDate.date_type)
      ) {
        remErrorMsg = t.invalidDeadlineReminderMsg;
        paint(false);
        return;
      }
      const fd = new FormData(e.currentTarget);
      const offsetType = String(fd.get('offset_type') || 'one_day_before');
      const customDt = String(fd.get('custom_datetime') || '');
      const channels = readChannelChoices(fd);
      if (!Object.values(channels).some(Boolean)) {
        remErrorMsg = t.noChannelSelectedErr;
        paint(false);
        return;
      }

      remSaving = true;
      remErrorMsg = '';
      paint(false);

      try {
        await api.createReminder({
          analysis_id: analysis.analysis_id || null,
          date_index: activeReminderDate.date_index,
          title: String(fd.get('title') || '').trim(),
          notes: String(fd.get('notes') || '').trim(),
          document_label: analysis.document_label || analysis.document_type,
          deadline_date: activeReminderDate.normalized_date,
          offset_type: offsetType,
          custom_datetime: offsetType === 'custom' ? customDt : undefined,
          channels,
        });
        remSaving = false;
        remSuccessMsg = t.reminderSavedMsg;
        activeReminderDate = null;
        paint(false);
        if (onReminderCreated) onReminderCreated();
      } catch (err) {
        remSaving = false;
        remErrorMsg = err.message || t.errorGeneric;
        paint(false);
      }
    });
  };

  paint(autoPlayVoice);
}

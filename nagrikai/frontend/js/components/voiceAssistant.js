import { SPEECH_LANG_CODES, UI_TRANSLATIONS } from '../i18n.js';
import { api } from '../api.js';
import { isServerTtsPreferred } from '../config.js';
import { getState } from '../state.js';
import { escapeHtml, iconSvg } from '../utils/dom.js';

let activeUtterance = null;
let activeAudioEl = null;
let activeAudioBlobUrl = null;
let activeAbortController = null;
let activeRecognition = null;
let lastAutoPlayedKey = '';
let speechStatus = 'idle'; // 'idle' | 'loading' | 'speaking' | 'paused'
let playToken = 0; // identifies the current speech queue; older queues ignore their callbacks
let currentSection = 0; // section of the explanation being read
let pendingLanguageResume = null; // { key, sectionIndex, language } while a switch translates
let playbackMode = null; // 'webspeech' | 'audio' | null
let volume = 0.9;
let autoplayBlocked = false;
let voiceNotice = '';
let showTranscript = false;
let qaState = {
  analysisId: '',
  question: '',
  asking: false,
  answer: '',
  error: '',
  isListening: false,
};

const serverAudioCache = new Map();

// The dashboard rebuilds its DOM on every state change, so speech events must update
// the panel that is on screen now, not the one that was mounted when playback began.
let currentMount = null; // { container, analysis, language }

function refreshMountedPanel() {
  const mount = currentMount;
  if (!mount || !mount.container.isConnected) return;
  mountVoiceAssistant(mount.container, {
    analysis: mount.analysis,
    language: mount.language,
    autoPlayOnMount: false,
  });
}

/**
 * Auto-play runs once per analysis so re-renders and language switches don't restart it.
 * Call this before an explicit request to play (e.g. "Listen again", a new result).
 */
export function allowVoiceAutoPlayAgain() {
  lastAutoPlayedKey = '';
}

/**
 * The explanation in fixed sections (empty ones stay as ''), so section N means the
 * same part of the document in every language: a language switch can continue from
 * the section being spoken instead of starting over.
 */
export function buildSpokenSections(analysis) {
  if (!analysis) return [];
  if (!analysis.is_project_relevant || analysis.state_mismatch) {
    return [String(analysis.short_classification_message || '').trim()];
  }
  const dates = Array.isArray(analysis.important_dates) ? analysis.important_dates : [];
  // Trailing full stops are dropped before joining so items don't end in "..".
  const actions = (Array.isArray(analysis.required_actions) ? analysis.required_actions : [])
    .map((action) => String(action).trim().replace(/[.।]+$/, ''))
    .filter(Boolean);
  return [
    [analysis.document_type, analysis.issuing_authority].filter(Boolean).map((s) => `${s}.`).join(' '),
    analysis.summary,
    analysis.why_received,
    analysis.what_it_means,
    dates.length ? `${dates.map((d) => `${d.label}: ${d.date_text}`).join('. ')}.` : '',
    actions.length ? `${actions.join('. ')}.` : '',
  ].map((part) => String(part || '').trim());
}

export function buildSpokenScript(analysis) {
  return buildSpokenSections(analysis).filter(Boolean).join(' ');
}

/** Sentence-sized pieces: Chrome stops long utterances, and small pieces cancel instantly. */
function splitIntoChunks(text, maxLength = 220) {
  const sentences = String(text).match(/[^.!?।]+[.!?।]*\s*/g) || [String(text)];
  const chunks = [];
  let current = '';
  for (const sentence of sentences) {
    if (current && (current + sentence).length > maxLength) {
      chunks.push(current.trim());
      current = '';
    }
    current += sentence;
  }
  if (current.trim()) chunks.push(current.trim());
  return chunks;
}

function webSpeechAvailable() {
  return typeof window !== 'undefined' && 'speechSynthesis' in window;
}

function speechRecAvailable() {
  return (
    typeof window !== 'undefined' &&
    ('SpeechRecognition' in window || 'webkitSpeechRecognition' in window)
  );
}

function findMatchingVoice(language) {
  if (!webSpeechAvailable()) return { voice: null, voicesLoaded: false };
  const voices = window.speechSynthesis.getVoices() || [];
  if (voices.length === 0) return { voice: null, voicesLoaded: false };
  const targetLangCode = SPEECH_LANG_CODES[language] || 'en-IN';
  const prefix = targetLangCode.split('-')[0].toLowerCase();
  const matched =
    voices.find((v) => String(v.lang).toLowerCase() === targetLangCode.toLowerCase()) ||
    voices.find((v) => String(v.lang).toLowerCase().startsWith(prefix)) ||
    null;
  return { voice: matched, voicesLoaded: true };
}

function cleanupAudioElement() {
  if (activeAudioEl) {
    activeAudioEl.pause();
    activeAudioEl.src = '';
    activeAudioEl = null;
  }
  if (activeAudioBlobUrl) {
    URL.revokeObjectURL(activeAudioBlobUrl);
    activeAudioBlobUrl = null;
  }
}

export function cleanupVoiceAssistant() {
  stopVoiceAssistantSpeech();
  if (activeRecognition) {
    try {
      activeRecognition.stop();
    } catch {
      // ignore
    }
    activeRecognition = null;
  }
  currentMount = null;
  currentSection = 0;
  lastAutoPlayedKey = '';
  autoplayBlocked = false;
  voiceNotice = '';
  showTranscript = false;
  qaState = {
    analysisId: '',
    question: '',
    asking: false,
    answer: '',
    error: '',
    isListening: false,
  };
}

function base64ToBlobUrl(base64, mimeType) {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  const blob = new Blob([bytes], { type: mimeType || 'audio/wav' });
  return URL.createObjectURL(blob);
}

function analysisKey(analysis) {
  return analysis?.analysis_id || 'temp';
}

/** Stops whatever is playing. Bumping the token makes every callback of the old queue a no-op. */
function haltPlayback() {
  playToken += 1;
  if (activeAbortController) {
    activeAbortController.abort();
    activeAbortController = null;
  }
  cleanupAudioElement();
  if (webSpeechAvailable()) {
    try {
      window.speechSynthesis.cancel();
    } catch {
      // ignore browser speech synthesis cleanup errors
    }
  }
  activeUtterance = null;
  playbackMode = null;
  speechStatus = 'idle';
}

export function stopVoiceAssistantSpeech() {
  haltPlayback();
  pendingLanguageResume = null;
}

/**
 * Called before the explanation language changes. Old-language speech stops at once.
 * If something was being read, remember the section so the explanation continues from
 * there in the new language as soon as the translated analysis is shown.
 */
export function prepareVoiceForLanguageSwitch(nextLanguage) {
  const mount = currentMount;
  const key = mount ? analysisKey(mount.analysis) : '';
  const pendingHere = pendingLanguageResume && pendingLanguageResume.key === key;
  const wasReading = speechStatus === 'speaking' || speechStatus === 'loading' || pendingHere;
  const sectionIndex = pendingHere ? pendingLanguageResume.sectionIndex : currentSection;
  haltPlayback();
  pendingLanguageResume =
    mount && wasReading ? { key, sectionIndex, language: nextLanguage } : null;
  if (pendingLanguageResume) speechStatus = 'loading'; // "preparing voice" until translated
  refreshMountedPanel();
}

/** After a switch settles: if the panel is not in the new language (translation failed or
 *  impossible), drop the pending continuation rather than reading the old language. */
export function settleVoiceLanguageSwitch() {
  const pending = pendingLanguageResume;
  if (!pending) return;
  const mount = currentMount;
  if (!mount || analysisKey(mount.analysis) !== pending.key || mount.language !== pending.language) {
    pendingLanguageResume = null;
    speechStatus = 'idle';
    refreshMountedPanel();
  }
}

function speakWithWebSpeech(sections, startIndex, language, isAutoAttempt, onUpdate) {
  const t = UI_TRANSLATIONS[language] || UI_TRANSLATIONS.English;
  const queue = [];
  sections.forEach((text, section) => {
    if (section < startIndex || !text) return;
    splitIntoChunks(text).forEach((chunk) => queue.push({ section, text: chunk }));
  });
  if (!webSpeechAvailable() || queue.length === 0) {
    speechStatus = 'idle';
    if (!webSpeechAvailable()) {
      voiceNotice = t.voiceUnsupportedNote;
      showTranscript = true;
    }
    onUpdate();
    return;
  }

  const targetLangCode = SPEECH_LANG_CODES[language] || 'en-IN';
  const { voice: matchedVoice, voicesLoaded } = findMatchingVoice(language);

  // If browser voices are loaded and no Indic voice exists for non-English language,
  // gracefully show explanation text without crashing.
  if (voicesLoaded && !matchedVoice && language !== 'English') {
    speechStatus = 'idle';
    playbackMode = null;
    voiceNotice = t.voiceNoIndicVoiceNote;
    showTranscript = true;
    onUpdate();
    return;
  }

  const token = ++playToken;
  const isCurrent = () => token === playToken;

  const speakAt = (position) => {
    if (!isCurrent()) return; // stopped or replaced: an old queue must never continue
    if (position >= queue.length) {
      playbackMode = null;
      speechStatus = 'idle';
      activeUtterance = null;
      currentSection = 0;
      onUpdate();
      return;
    }
    const item = queue[position];
    const sectionChanged = item.section !== currentSection;
    currentSection = item.section;
    // A new utterance per piece, created in the language being read now.
    const utterance = new SpeechSynthesisUtterance(item.text);
    utterance.lang = targetLangCode;
    if (matchedVoice) utterance.voice = matchedVoice;
    utterance.volume = volume;
    utterance.rate = 0.96;
    utterance.onstart = () => {
      if (!isCurrent()) return;
      const changed = speechStatus !== 'speaking';
      playbackMode = 'webspeech';
      speechStatus = 'speaking';
      autoplayBlocked = false;
      if (changed || sectionChanged) onUpdate();
    };
    utterance.onpause = () => {
      if (!isCurrent()) return;
      speechStatus = 'paused';
      onUpdate();
    };
    utterance.onresume = () => {
      if (!isCurrent()) return;
      speechStatus = 'speaking';
      onUpdate();
    };
    utterance.onend = () => speakAt(position + 1);
    utterance.onerror = (event) => {
      // cancel() reports the cut-off utterance as an error: that is a stop, not a failure.
      if (!isCurrent() || event?.error === 'interrupted' || event?.error === 'canceled') return;
      playbackMode = null;
      speechStatus = 'idle';
      activeUtterance = null;
      if (isAutoAttempt && position === 0) {
        autoplayBlocked = true;
      } else if (language !== 'English') {
        voiceNotice = t.voiceNoIndicVoiceNote;
        showTranscript = true;
      }
      onUpdate();
    };
    activeUtterance = utterance;
    window.speechSynthesis.speak(utterance);
  };

  try {
    window.speechSynthesis.cancel(); // nothing queued from before may play after this
    playbackMode = 'webspeech';
    speechStatus = 'speaking';
    currentSection = queue[0].section;
    onUpdate();
    speakAt(0);

    if (isAutoAttempt) {
      setTimeout(() => {
        if (
          isCurrent() &&
          playbackMode === 'webspeech' &&
          !window.speechSynthesis.speaking &&
          !window.speechSynthesis.pending
        ) {
          autoplayBlocked = true;
          speechStatus = 'idle';
          onUpdate();
        }
      }, 500);
    }
  } catch {
    speechStatus = 'idle';
    playbackMode = null;
    if (isAutoAttempt) {
      autoplayBlocked = true;
    } else {
      voiceNotice = t.voiceUnsupportedNote;
      showTranscript = true;
    }
    onUpdate();
  }
}

// Gemini returns at most about a minute of audio per request and takes several seconds
// to produce it, so the explanation is voiced in sentence-sized pieces: the first piece
// plays as soon as it is ready while the next ones are generated behind it.
const SERVER_PIECE_CHARS = 250;
const SERVER_PREFETCH = 2;
const SERVER_CACHE_LIMIT = 24;

function cacheServerAudio(key, value) {
  serverAudioCache.delete(key);
  serverAudioCache.set(key, value);
  while (serverAudioCache.size > SERVER_CACHE_LIMIT) {
    serverAudioCache.delete(serverAudioCache.keys().next().value);
  }
}

function voiceErrorMessage(err, t) {
  const byCode = {
    ai_quota_exceeded: t.aiQuotaErr,
    ai_busy: t.aiBusyErr,
    ai_key_invalid: t.aiKeyInvalidErr,
    ai_permission_denied: t.aiPermissionErr,
    ai_model_unavailable: t.aiModelUnavailableErr,
    ai_not_configured: t.aiNotConfiguredErr,
  };
  return [t.voiceGenerationFailedNote, (err && byCode[err.code]) || ''].filter(Boolean).join(' ');
}

// After the AI voice fails, the browser voice is used for a while before the server is
// asked again: a used-up quota does not come back within minutes, an overload might.
const SERVER_VOICE_REST_MS = {
  ai_quota_exceeded: 10 * 60 * 1000,
  ai_key_invalid: 10 * 60 * 1000,
  ai_permission_denied: 10 * 60 * 1000,
  ai_model_unavailable: 10 * 60 * 1000,
  ai_not_configured: 10 * 60 * 1000,
  tts_disabled: 10 * 60 * 1000,
  default: 60 * 1000,
};
let serverVoiceRestUntil = 0;

function serverVoiceResting() {
  return Date.now() < serverVoiceRestUntil && webSpeechAvailable();
}

function speakWithServerVoice(sections, startIndex, language, isAutoAttempt, onUpdate) {
  const t = UI_TRANSLATIONS[language] || UI_TRANSLATIONS.English;
  const queue = [];
  sections.forEach((text, section) => {
    if (section < startIndex || !text) return;
    splitIntoChunks(text, SERVER_PIECE_CHARS).forEach((chunk) => queue.push({ section, text: chunk }));
  });
  if (!queue.length) return;

  const token = playToken;
  const controller = new AbortController();
  activeAbortController = controller;
  const isCurrent = () => token === playToken && !controller.signal.aborted;
  const pending = new Map(); // position -> Promise of { base64, mimeType }

  const fetchAt = (position) => {
    if (position >= queue.length || pending.has(position)) return;
    const key = `${language}::${queue[position].text}`;
    const cached = serverAudioCache.get(key);
    const promise = cached
      ? Promise.resolve(cached)
      : api.speakText(queue[position].text, language, controller.signal).then((res) => {
          if (!res || !res.audioBase64) throw new Error('The server returned no audio.');
          const data = { base64: res.audioBase64, mimeType: res.mimeType || 'audio/wav' };
          cacheServerAudio(key, data);
          return data;
        });
    promise.catch(() => {}); // reported when the piece is due
    pending.set(position, promise);
  };

  const fail = (err, position = 0) => {
    if (!isCurrent()) return;
    cleanupAudioElement();
    playbackMode = null;
    speechStatus = 'idle';
    if (err && err.name === 'NotAllowedError') {
      autoplayBlocked = true; // the browser wants a click first; "Play" works
      onUpdate();
      return;
    }
    controller.abort(); // no more AI voice requests for this reading
    serverVoiceRestUntil =
      Date.now() + (SERVER_VOICE_REST_MS[err && err.code] || SERVER_VOICE_REST_MS.default);
    if (webSpeechAvailable()) {
      // Every AI voice option failed (quota, overload, setup): the browser reads on
      // from the same section, in the same language, and says so.
      const from = queue[Math.min(position, queue.length - 1)].section;
      voiceNotice = t.voiceBrowserFallbackNote;
      speakWithWebSpeech(sections, from, language, isAutoAttempt, onUpdate);
      return;
    }
    // Never silent and never another language: say why, keep the written text.
    voiceNotice = voiceErrorMessage(err, t);
    showTranscript = true;
    onUpdate();
  };

  const playAt = async (position) => {
    if (!isCurrent()) return;
    if (position >= queue.length) {
      cleanupAudioElement();
      playbackMode = null;
      speechStatus = 'idle';
      currentSection = 0;
      onUpdate();
      return;
    }
    for (let ahead = position; ahead <= position + SERVER_PREFETCH; ahead += 1) fetchAt(ahead);
    let data;
    try {
      data = await pending.get(position);
    } catch (err) {
      fail(err, position);
      return;
    }
    if (!isCurrent()) return;
    pending.delete(position);
    cleanupAudioElement();
    activeAudioBlobUrl = base64ToBlobUrl(data.base64, data.mimeType);
    const audio = new Audio(activeAudioBlobUrl);
    audio.volume = volume;
    activeAudioEl = audio;
    audio.onended = () => {
      if (isCurrent()) void playAt(position + 1);
    };
    audio.onerror = () => fail(new Error('The audio could not be played.'), position);
    const item = queue[position];
    const sectionChanged = item.section !== currentSection;
    currentSection = item.section;
    if (speechStatus === 'paused') {
      onUpdate(); // paused while this piece was generated: "Resume" starts it
      return;
    }
    try {
      await audio.play();
    } catch (err) {
      fail(err, position);
      return;
    }
    if (!isCurrent()) {
      audio.pause();
      return;
    }
    // "Speaking" only once audio is really playing.
    const changed = speechStatus !== 'speaking' || sectionChanged;
    speechStatus = 'speaking';
    autoplayBlocked = false;
    if (changed) onUpdate();
  };

  playbackMode = 'audio';
  speechStatus = 'loading';
  currentSection = queue[0].section;
  onUpdate();
  void playAt(0);
}

/** Reads `content` (sections, or one text such as a Q&A answer) from section `startIndex`. */
async function startSpeech(content, language, isAutoAttempt, onUpdate, startIndex = 0) {
  const sections = (Array.isArray(content) ? content : [content]).map((s) => String(s || '').trim());
  const remaining = sections.slice(startIndex).filter(Boolean);
  if (!remaining.length) return;

  haltPlayback();
  voiceNotice = '';
  autoplayBlocked = false;

  const sys = getState().systemStatus;
  const serverTtsActive =
    isServerTtsPreferred() ||
    (sys && sys.ttsProvider && sys.ttsProvider !== 'browser_web_speech');

  if (serverTtsActive && !serverVoiceResting()) {
    speakWithServerVoice(sections, startIndex, language, isAutoAttempt, onUpdate);
    return;
  }
  if (serverTtsActive) {
    // The AI voice failed moments ago: read with the browser voice meanwhile.
    voiceNotice = (UI_TRANSLATIONS[language] || UI_TRANSLATIONS.English).voiceBrowserFallbackNote;
  }
  speakWithWebSpeech(sections, startIndex, language, isAutoAttempt, onUpdate);
}

export function mountVoiceAssistant(container, { analysis, language, autoPlayOnMount = false }) {
  if (!container || !analysis) return;

  const t = UI_TRANSLATIONS[language] || UI_TRANSLATIONS.English;
  const spokenScript = buildSpokenScript(analysis);

  if (qaState.analysisId !== (analysis.analysis_id || '')) {
    qaState = {
      analysisId: analysis.analysis_id || '',
      question: '',
      asking: false,
      answer: '',
      error: '',
      isListening: false,
    };
    voiceNotice = '';
    showTranscript = false;
  }

  if (!currentMount || analysisKey(currentMount.analysis) !== analysisKey(analysis)) {
    currentSection = 0; // a different document starts from its beginning
  }
  currentMount = { container, analysis, language };
  const rerender = refreshMountedPanel;
  const spokenSections = buildSpokenSections(analysis);

  const pending = pendingLanguageResume;
  if (pending && pending.key === analysisKey(analysis) && pending.language === language) {
    // The translated analysis is on screen: continue from the section that was being read.
    pendingLanguageResume = null;
    setTimeout(() => {
      void startSpeech(spokenSections, language, false, rerender, pending.sectionIndex);
    }, 60);
  } else if (autoPlayOnMount && spokenScript && !pending) {
    // Automatic playback once per result; a language switch is handled above, never here.
    const autoKey = analysisKey(analysis);
    if (lastAutoPlayedKey !== autoKey) {
      lastAutoPlayedKey = autoKey;
      setTimeout(() => {
        void startSpeech(spokenSections, language, true, rerender);
      }, 60);
    }
  }

  const isActive =
    speechStatus === 'loading' || speechStatus === 'speaking' || speechStatus === 'paused';

  const statusText =
    speechStatus === 'loading'
      ? t.voiceGenerating
      : speechStatus === 'speaking'
        ? t.voiceSpeaking
        : speechStatus === 'paused'
          ? t.voicePaused
          : autoplayBlocked
            ? t.voiceAutoplayBlocked
            : t.voiceReadyPrompt;

  container.innerHTML = `
    <div class="rounded-3xl bg-[#0A5C44] text-white p-5 sm:p-6 border-2 border-[#FFD233]/40">
      <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div class="flex items-center gap-3">
          <div class="w-11 h-11 rounded-2xl bg-[#FFD233] text-[#152922] flex items-center justify-center shrink-0">
            ${
              speechStatus === 'loading'
                ? iconSvg('loader', 'w-5 h-5 animate-spin')
                : iconSvg('volume', 'w-5 h-5')
            }
          </div>
          <div>
            <h3 class="font-display text-lg font-bold tracking-tight">
              ${escapeHtml(t.voiceTitle)} (${escapeHtml(t.languageNames[language] || language)})
            </h3>
            <p class="text-xs text-[#E3F1EB]">${escapeHtml(statusText)}</p>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          ${
            speechStatus === 'idle'
              ? `
            <button
              type="button"
              id="va-play-btn"
              ${!spokenScript ? 'disabled' : ''}
              class="inline-flex items-center gap-1.5 px-4 py-2 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white text-sm font-semibold transition-colors whitespace-nowrap shrink-0 disabled:opacity-50"
            >
              ${iconSvg('play', 'w-4 h-4')}
              ${escapeHtml(t.voicePlay)}
            </button>
          `
              : speechStatus === 'speaking'
                ? `
            <button
              type="button"
              id="va-pause-btn"
              class="inline-flex items-center gap-1.5 px-4 py-2 rounded-full bg-[#FFD233] text-[#152922] text-sm font-semibold transition-colors whitespace-nowrap shrink-0"
            >
              ${iconSvg('pause', 'w-4 h-4')}
              ${escapeHtml(t.voicePause)}
            </button>
          `
                : speechStatus === 'paused'
                  ? `
            <button
              type="button"
              id="va-resume-btn"
              class="inline-flex items-center gap-1.5 px-4 py-2 rounded-full bg-[#FFD233] text-[#152922] text-sm font-semibold transition-colors whitespace-nowrap shrink-0"
            >
              ${iconSvg('play', 'w-4 h-4')}
              ${escapeHtml(t.voiceResume)}
            </button>
          `
                  : ''
          }

          <button
            type="button"
            id="va-stop-btn"
            ${!isActive ? 'disabled' : ''}
            class="inline-flex items-center gap-1.5 px-4 py-2 rounded-full text-sm font-bold transition-colors whitespace-nowrap shrink-0 ${
              isActive
                ? 'bg-[#F25438] hover:bg-[#dc4327] text-white'
                : 'bg-white/15 text-white/60 cursor-not-allowed'
            }"
          >
            ${iconSvg('square', 'w-3.5 h-3.5', 'currentColor')}
            ${escapeHtml(t.voiceStop)}
          </button>

          <button
            type="button"
            id="va-replay-btn"
            ${!spokenScript ? 'disabled' : ''}
            class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-full bg-white/15 hover:bg-white/25 text-white text-sm font-medium transition-colors whitespace-nowrap shrink-0 disabled:opacity-40"
          >
            ${iconSvg('rotate-ccw', 'w-3.5 h-3.5')}
            ${escapeHtml(t.voiceReplay)}
          </button>

          <label class="flex items-center gap-2 ml-1 text-xs text-[#C8E3D6]">
            <span>${escapeHtml(t.voiceVolumeLabel)}</span>
            <input
              id="va-volume-slider"
              type="range"
              min="0"
              max="1"
              step="0.1"
              value="${volume}"
              class="w-20 accent-[#FFD233]"
              aria-label="${escapeHtml(t.voiceVolumeLabel)}"
            />
          </label>
        </div>
      </div>

      ${voiceNotice ? `<p class="mt-3 text-xs font-medium text-[#FFD233]">${escapeHtml(voiceNotice)}</p>` : ''}

      ${
        showTranscript && spokenScript
          ? `
        <div class="mt-3 rounded-2xl bg-white/10 border border-white/15 p-4 space-y-1.5">
          <p class="text-[11px] font-bold uppercase tracking-wider text-[#FFD233]">
            ${escapeHtml(t.voiceTranscriptLabel)}
          </p>
          <p class="text-sm text-[#FBF6E6] leading-relaxed">${escapeHtml(spokenScript)}</p>
        </div>
      `
          : ''
      }

      ${
        analysis.is_project_relevant && analysis.analysis_id
          ? `
        <div class="mt-4 pt-4 border-t border-white/15">
          <form id="va-qa-form" class="flex flex-col sm:flex-row gap-2">
            <input
              id="va-qa-input"
              type="text"
              value="${escapeHtml(qaState.question)}"
              placeholder="${escapeHtml(t.voiceAskPlaceholder)}"
              class="flex-1 rounded-xl bg-white/10 border border-white/20 px-4 py-2.5 text-sm text-white placeholder:text-[#C8E3D6]/70 focus:outline-none focus:border-[#FFD233]"
            />
            <div class="flex items-center gap-2">
              ${
                speechRecAvailable()
                  ? `
                <button
                  type="button"
                  id="va-mic-btn"
                  class="inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-colors whitespace-nowrap shrink-0 ${
                    qaState.isListening
                      ? 'bg-[#F25438] text-white'
                      : 'bg-white/15 hover:bg-white/25 text-white'
                  }"
                >
                  ${iconSvg(qaState.isListening ? 'mic-off' : 'mic', 'w-4 h-4')}
                  ${escapeHtml(qaState.isListening ? t.voiceListeningBtn : t.voiceMicBtn)}
                </button>
              `
                  : ''
              }
              <button
                type="submit"
                id="va-ask-submit"
                ${qaState.asking || !qaState.question.trim() ? 'disabled' : ''}
                class="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-[#FFD233] hover:bg-[#f2c422] text-[#152922] text-sm font-semibold transition-colors whitespace-nowrap shrink-0 disabled:opacity-50"
              >
                ${iconSvg('send', 'w-4 h-4')}
                ${escapeHtml(qaState.asking ? '...' : t.voiceAskBtn)}
              </button>
            </div>
          </form>

          ${qaState.error ? `<p class="mt-2 text-xs text-[#FFD233]">${escapeHtml(qaState.error)}</p>` : ''}
          ${
            qaState.answer
              ? `<div class="mt-3 rounded-xl bg-white/10 p-3.5 text-sm text-[#FBF6E6] leading-relaxed">${escapeHtml(qaState.answer)}</div>`
              : ''
          }
        </div>
      `
          : ''
      }
    </div>
  `;

  container.querySelector('#va-play-btn')?.addEventListener('click', () => {
    void startSpeech(spokenSections, language, false, rerender);
  });

  container.querySelector('#va-pause-btn')?.addEventListener('click', () => {
    if (playbackMode === 'audio' && activeAudioEl) {
      activeAudioEl.pause();
      speechStatus = 'paused';
      rerender();
    } else if (playbackMode === 'webspeech' && webSpeechAvailable()) {
      window.speechSynthesis.pause();
      speechStatus = 'paused';
      rerender();
    }
  });

  container.querySelector('#va-resume-btn')?.addEventListener('click', () => {
    if (playbackMode === 'audio' && activeAudioEl) {
      void activeAudioEl.play();
      speechStatus = 'speaking';
      rerender();
    } else if (playbackMode === 'webspeech' && webSpeechAvailable()) {
      window.speechSynthesis.resume();
      speechStatus = 'speaking';
      rerender();
    }
  });

  container.querySelector('#va-stop-btn')?.addEventListener('click', () => {
    stopVoiceAssistantSpeech();
    rerender();
  });

  container.querySelector('#va-replay-btn')?.addEventListener('click', () => {
    void startSpeech(spokenSections, language, false, rerender);
  });

  container.querySelector('#va-volume-slider')?.addEventListener('input', (e) => {
    volume = Number(e.target.value);
    if (activeAudioEl) activeAudioEl.volume = volume;
  });

  const qaInput = container.querySelector('#va-qa-input');
  const askSubmit = container.querySelector('#va-ask-submit');
  qaInput?.addEventListener('input', (e) => {
    qaState.question = e.target.value;
    if (askSubmit) {
      askSubmit.disabled = qaState.asking || !qaState.question.trim();
    }
  });

  container.querySelector('#va-mic-btn')?.addEventListener('click', () => {
    if (!speechRecAvailable()) return;
    if (qaState.isListening && activeRecognition) {
      activeRecognition.stop();
      qaState.isListening = false;
      rerender();
      return;
    }
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) return;

    const rec = new SpeechRec();
    rec.lang = SPEECH_LANG_CODES[language] || 'en-IN';
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    rec.onresult = (event) => {
      const transcript = event.results?.[0]?.[0]?.transcript || '';
      if (transcript) {
        qaState.question = transcript;
      }
      qaState.isListening = false;
      rerender();
    };
    rec.onerror = () => {
      qaState.isListening = false;
      rerender();
    };
    rec.onend = () => {
      qaState.isListening = false;
      rerender();
    };
    activeRecognition = rec;
    qaState.isListening = true;
    rerender();
    rec.start();
  });

  container.querySelector('#va-qa-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!qaState.question.trim() || !analysis.analysis_id) return;
    qaState.asking = true;
    qaState.error = '';
    rerender();

    try {
      const res = await api.askDocumentQuestion(
        analysis.analysis_id,
        qaState.question.trim(),
        language
      );
      qaState.answer = res.answer;
      qaState.asking = false;
      rerender();
      void startSpeech(res.answer, language, false, rerender);
    } catch (err) {
      qaState.asking = false;
      qaState.error = err.message || t.errorGeneric;
      rerender();
    }
  });
}

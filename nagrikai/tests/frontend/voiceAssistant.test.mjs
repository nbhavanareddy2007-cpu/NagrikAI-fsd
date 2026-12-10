// Voice explanation: when every AI (Gemini) voice option fails, the browser's own
// speechSynthesis reads the explanation instead, in the same language.
// Run: node --test nagrikai/tests/frontend/
import './esm-loader.mjs';
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const spoken = [];
const fetches = [];
let fetchReply = null;

class FakeUtterance {
  constructor(text) {
    this.text = text;
  }
}

function installBrowser({ speech = true } = {}) {
  spoken.length = 0;
  fetches.length = 0;
  const synth = {
    speaking: false,
    pending: false,
    getVoices: () => [{ lang: 'kn-IN' }, { lang: 'en-IN' }],
    cancel() {},
    pause() {},
    resume() {},
    speak(utterance) {
      spoken.push({ text: utterance.text, lang: utterance.lang });
      setTimeout(() => {
        utterance.onstart?.();
        utterance.onend?.();
      }, 0);
    },
  };
  globalThis.window = {
    location: { hostname: 'localhost', protocol: 'http:', search: '' },
    NAGRIKAI_CONFIG: { SERVER_TTS_ENABLED: true }, // as on Render: TTS_PROVIDER=gemini_tts
  };
  if (speech) {
    globalThis.window.speechSynthesis = synth;
    globalThis.SpeechSynthesisUtterance = FakeUtterance;
  }
  globalThis.fetch = async (url, options) => {
    fetches.push({ url, body: JSON.parse(options.body) });
    return fetchReply();
  };
}

installBrowser();
const voice = await import('../../frontend/js/components/voiceAssistant.js');
const { UI_TRANSLATIONS } = await import('../../frontend/js/i18n.js');

function jsonReply(status, body) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const quotaUsedUp = () =>
  jsonReply(503, { error: 'Voice could not be generated right now.', code: 'ai_quota_exceeded' });

function fakeContainer() {
  const handlers = {};
  return {
    handlers,
    _html: '',
    isConnected: true,
    set innerHTML(html) {
      this._html = html;
      for (const key of Object.keys(handlers)) delete handlers[key];
    },
    get innerHTML() {
      return this._html;
    },
    querySelector(selector) {
      if (!selector.startsWith('#') || !this._html.includes(`id="${selector.slice(1)}"`)) return null;
      return {
        value: '',
        addEventListener: (type, fn) => {
          handlers[`${selector}:${type}`] = fn;
        },
      };
    },
  };
}

const analysis = {
  analysis_id: 'a1',
  is_project_relevant: true,
  state_mismatch: false,
  document_type: 'ಆಸ್ತಿ ತೆರಿಗೆ ನೋಟಿಸ್',
  issuing_authority: 'ಬಿಬಿಎಂಪಿ',
  summary: 'ನಿಮ್ಮ ಆಸ್ತಿ ತೆರಿಗೆ ಬಾಕಿ ಇದೆ.',
  why_received: 'ಪಾವತಿ ದಿನಾಂಕ ಮೀರಿದೆ.',
  what_it_means: 'ದಂಡ ಸೇರಬಹುದು.',
  important_dates: [],
  required_actions: ['ತೆರಿಗೆ ಪಾವತಿಸಿ'],
};

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Presses Play and waits until the reading has finished (the Play button is back). */
async function play(container, language = 'Kannada') {
  voice.mountVoiceAssistant(container, { analysis, language });
  container.handlers['#va-play-btn:click']();
  for (let waited = 0; waited < 2000; waited += 10) {
    await pause(10);
    if (container.handlers['#va-play-btn:click']) return;
  }
  throw new Error('the reading did not finish');
}

beforeEach(() => {
  voice.cleanupVoiceAssistant();
  installBrowser();
  fetchReply = quotaUsedUp;
});

test('all Gemini voice options used up: the browser voice reads it in the same language', async () => {
  const container = fakeContainer();
  await play(container);
  assert.equal(fetches.length >= 1, true, 'the AI voice was asked first');
  assert.ok(spoken.length > 0, 'the browser voice read the explanation');
  assert.ok(spoken.every((u) => u.lang === 'kn-IN'), 'in Kannada, never another language');
  assert.ok(spoken[0].text.includes('ಆಸ್ತಿ ತೆರಿಗೆ ನೋಟಿಸ್'), 'from the first section');
  assert.ok(container.innerHTML.includes(UI_TRANSLATIONS.Kannada.voiceBrowserFallbackNote), 'and says so');
});

test('after a quota failure the next play goes straight to the browser voice', async () => {
  const container = fakeContainer();
  await play(container);
  fetches.length = 0;
  spoken.length = 0;
  await play(container);
  assert.equal(fetches.length, 0, 'the used-up AI voice is not asked again');
  assert.ok(spoken.length > 0);
});

test('setup problems (invalid key) also fall back to the browser voice', async () => {
  fetchReply = () => jsonReply(503, { error: 'Gemini rejected the key.', code: 'ai_key_invalid' });
  const container = fakeContainer();
  await play(container, 'English');
  assert.ok(spoken.length > 0);
  assert.ok(spoken.every((u) => u.lang === 'en-IN'));
});

test('without speechSynthesis the reason is shown and the written explanation stays', async () => {
  voice.cleanupVoiceAssistant();
  installBrowser({ speech: false });
  fetchReply = quotaUsedUp;
  const container = fakeContainer();
  await play(container, 'English');
  const t = UI_TRANSLATIONS.English;
  assert.equal(spoken.length, 0);
  assert.ok(container.innerHTML.includes(t.voiceGenerationFailedNote));
  assert.ok(container.innerHTML.includes(analysis.summary), 'the transcript is shown');
});

test('the browser fallback note exists in every language', () => {
  for (const [language, t] of Object.entries(UI_TRANSLATIONS)) {
    assert.ok(t.voiceBrowserFallbackNote, `missing in ${language}`);
  }
});

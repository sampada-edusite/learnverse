import { Platform } from 'react-native';
import { duckBackgroundMusic } from './soundEffects';

let isMutedGlobal = false;
let activeUtterance: any = null;
let cachedVoices: any[] = [];
let voicesLoaded = false;
let cancelTimeoutId: any = null;

// Initialize voices eagerly if in browser
if (Platform.OS === 'web' && typeof window !== 'undefined' && 'speechSynthesis' in window) {
  const loadVoices = () => {
    try {
      const v = window.speechSynthesis.getVoices();
      if (v && v.length > 0) {
        cachedVoices = v;
        voicesLoaded = true;
      }
    } catch (e) {}
  };

  loadVoices();
  if (typeof window.speechSynthesis.onvoiceschanged !== 'undefined') {
    window.speechSynthesis.onvoiceschanged = loadVoices;
  }
}

export const isSpeechSupported = (): boolean => {
  return (
    Platform.OS === 'web' &&
    typeof window !== 'undefined' &&
    'speechSynthesis' in window &&
    'SpeechSynthesisUtterance' in window
  );
};

export const setSpeechMuted = (muted: boolean) => {
  isMutedGlobal = muted;
  if (muted) {
    stopSpeech();
  }
};

export const getSpeechMuted = (): boolean => isMutedGlobal;

/**
 * Selects the warmest, most clear English voice available on the device/browser
 */
const selectBestVoice = (lang: 'en' | 'mr' = 'en'): any => {
  if (!cachedVoices || cachedVoices.length === 0) {
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      cachedVoices = window.speechSynthesis.getVoices() || [];
    }
  }

  if (cachedVoices.length === 0) return null;

  if (lang === 'mr') {
    // Marathi voice if the device has one; Hindi shares the script and reads Marathi acceptably.
    const mr = cachedVoices.find((v) => v.lang && v.lang.toLowerCase().startsWith('mr'));
    if (mr) return mr;
    const hi = cachedVoices.find((v) => v.lang && v.lang.toLowerCase().startsWith('hi'));
    return hi || null;
  }

  // 1. Indian English voice (friendly, authentic pacing for MH Board)
  const indianVoice = cachedVoices.find(
    (v) =>
      v.lang === 'en-IN' ||
      v.lang === 'en_IN' ||
      (v.name && (v.name.includes('India') || v.name.includes('Hindi') || v.name.includes('Veena') || v.name.includes('Rishi')))
  );
  if (indianVoice) return indianVoice;

  // 2. Clear Natural / Google English voices
  const naturalVoice = cachedVoices.find(
    (v) =>
      (v.name && (v.name.includes('Natural') || v.name.includes('Google') || v.name.includes('Samantha') || v.name.includes('Zira'))) &&
      v.lang && v.lang.startsWith('en')
  );
  if (naturalVoice) return naturalVoice;

  // 3. Any English voice
  const anyEnglish = cachedVoices.find((v) => v.lang && v.lang.startsWith('en'));
  if (anyEnglish) return anyEnglish;

  // 4. Default voice
  return cachedVoices.find((v) => v.default) || cachedVoices[0];
};

/**
 * The read-aloud request that is currently playing. Exactly one of onEnd / onError is delivered
 * per request. A request that is cut off (stopSpeech, or a newer speakText) is reported through
 * onError only - never onEnd - so "when reading finishes" callbacks do not run for speech that
 * was cut off.
 */
let activeRequest: { finish: (how: 'end' | 'error' | 'interrupted', err?: any) => void } | null = null;
let watchdogId: any = null;

const interruptActiveRequest = () => {
  const r = activeRequest;
  activeRequest = null;
  r?.finish('interrupted');
};

export const speakText = (
  text: string,
  options?: {
    rate?: number;
    pitch?: number;
    /** Reading language; default English. */
    lang?: 'en' | 'mr';
    onStart?: () => void;
    onEnd?: () => void;
    onError?: (err: any) => void;
  }
) => {
  interruptActiveRequest();
  if (watchdogId) {
    clearTimeout(watchdogId);
    watchdogId = null;
  }

  let done = false;
  const request = {
    finish: (how: 'end' | 'error' | 'interrupted', err?: any) => {
      if (done) return;
      done = true;
      if (activeRequest === request) activeRequest = null;
      if (watchdogId) {
        clearTimeout(watchdogId);
        watchdogId = null;
      }
      duckBackgroundMusic(false);
      activeUtterance = null;
      if (how === 'end') options?.onEnd?.();
      else if (how === 'interrupted') options?.onError?.({ error: 'interrupted' });
      else if (options?.onError) options.onError(err);
      else options?.onEnd?.(); // speech failed: carry on as if it had been read
    },
  };
  activeRequest = request;

  if (isMutedGlobal) {
    request.finish('end');
    return;
  }

  if (!isSpeechSupported()) {
    // Graceful fallback for non-web environments
    if (options?.onStart) options.onStart();
    setTimeout(() => request.finish('end'), 1200);
    return;
  }

  try {
    if (cancelTimeoutId) {
      clearTimeout(cancelTimeoutId);
      cancelTimeoutId = null;
    }

    // Cancel ongoing speech to avoid overlapping narration
    window.speechSynthesis.cancel();
    duckBackgroundMusic(false);

    // Safety timeout: prevents Chromium issue #63882 where cancel immediately before speak drops utterance
    cancelTimeoutId = setTimeout(() => {
      cancelTimeoutId = null;
      if (done) return;
      try {
        // Resume synthesis if paused/suspended
        if (window.speechSynthesis.paused) {
          window.speechSynthesis.resume();
        }

        const utterance = new SpeechSynthesisUtterance(text);
        activeUtterance = utterance; // Prevent garbage collection mid-speech

        utterance.rate = options?.rate ?? 0.88; // Gentle, clear tempo for primary school learners
        utterance.pitch = options?.pitch ?? 1.1; // Friendly, warm pitch

        const voice = selectBestVoice(options?.lang || 'en');
        const fallbackLang = options?.lang === 'mr' ? 'mr-IN' : 'en-IN';
        if (voice) {
          utterance.voice = voice;
          utterance.lang = voice.lang || fallbackLang;
        } else {
          utterance.lang = fallbackLang;
        }

        // Chrome sometimes never fires onstart/onend (no voice for the language, or long
        // utterances). Without this the next step - e.g. opening the microphone - would never
        // happen. It only finishes the request once the browser has really stopped talking.
        const startedAt = Date.now();
        let started = false;
        const poll = () => {
          watchdogId = setTimeout(() => {
            if (done) return;
            let busy = true;
            try {
              busy = window.speechSynthesis.speaking || window.speechSynthesis.pending;
            } catch {}
            const waited = Date.now() - startedAt;
            // Finished talking without onend, never started, or stuck far too long.
            if ((started && !busy) || (!started && waited > 6000) || waited > 90000) {
              request.finish('end'); // mark done first so the cancel below is not an "interruption"
              if (busy) {
                try { window.speechSynthesis.cancel(); } catch {}
              }
              return;
            }
            poll();
          }, 700);
        };
        poll();

        utterance.onstart = () => {
          if (done) return;
          started = true;
          duckBackgroundMusic(true); // Lower BGM during speech
          if (options?.onStart) options.onStart();
        };

        utterance.onend = () => request.finish('end');

        utterance.onerror = (e: any) => {
          if (e?.error === 'interrupted' || e?.error === 'canceled') {
            request.finish('interrupted');
            return;
          }
          console.warn('SpeechSynthesis utterance error:', e?.error || e);
          request.finish('error', e);
        };

        window.speechSynthesis.speak(utterance);
      } catch (err) {
        console.warn('Failed to speak utterance:', err);
        request.finish('error', err);
      }
    }, 45);
  } catch (e) {
    console.warn('SpeechSynthesis error:', e);
    request.finish('error', e);
  }
};

export const stopSpeech = () => {
  duckBackgroundMusic(false);
  activeUtterance = null;
  if (cancelTimeoutId) {
    clearTimeout(cancelTimeoutId);
    cancelTimeoutId = null;
  }
  interruptActiveRequest();
  if (Platform.OS === 'web' && typeof window !== 'undefined' && 'speechSynthesis' in window) {
    try {
      window.speechSynthesis.cancel();
    } catch (e) {}
  }
};

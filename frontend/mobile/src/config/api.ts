import AsyncStorage from '@react-native-async-storage/async-storage';
import { Platform, NativeModules } from 'react-native';

const STORAGE_KEY_API_URL = '@samsukh_api_url';

export const getBundlerHost = (): string | null => {
  try {
    const scriptURL: string = NativeModules?.SourceCode?.scriptURL || '';
    if (scriptURL) {
      const match = scriptURL.match(/^https?:\/\/([^:/]+)/);
      if (match && match[1]) {
        const host = match[1];
        if (host !== 'localhost' && host !== '127.0.0.1') {
          return host;
        }
      }
    }
  } catch {}
  return null;
};

// Optional build-time default for hosted builds (e.g. the Vercel web app):
//   EXPO_PUBLIC_API_URL=https://your-api.example.com npx expo export --platform web
// Unset = previous behaviour. A URL saved in the in-app Server settings always wins.
const CONFIGURED_API_URL = (process.env.EXPO_PUBLIC_API_URL || '').trim().replace(/\/+$/, '');

// The hosted web app (Vercel) serves the API under /api on its own domain (see /vercel.json and
// /api/index.py). On localhost the developer's backend on port 8000 is used as before.
const hostedWebApiUrl = (): string => {
  if (Platform.OS !== 'web' || typeof window === 'undefined' || !window.location) return '';
  const { hostname, origin } = window.location;
  if (!hostname || hostname === 'localhost' || hostname === '127.0.0.1' || /^(10|192\.168|172\.(1[6-9]|2\d|3[01]))\./.test(hostname)) return '';
  return `${origin}/api`;
};

// Default URL: configured URL, else same-domain API on the hosted web app, else auto-detect computer IP
// from Metro scriptURL, else platform fallback
const detectedHost = getBundlerHost();
const HOSTED_API_URL = CONFIGURED_API_URL || hostedWebApiUrl();
let currentApiUrl = HOSTED_API_URL
  ? HOSTED_API_URL
  : detectedHost
  ? `http://${detectedHost}:8000`
  : Platform.OS === 'android'
  ? 'http://10.0.2.2:8000'
  : 'http://127.0.0.1:8000';

export const initApiUrl = async (): Promise<string> => {
  try {
    const saved = await AsyncStorage.getItem(STORAGE_KEY_API_URL);
    if (saved && saved.trim()) {
      currentApiUrl = saved.trim();
    } else if (!HOSTED_API_URL) {
      const host = getBundlerHost();
      if (host) {
        currentApiUrl = `http://${host}:8000`;
      }
    }
  } catch (e) {
    console.error('Error loading API URL:', e);
  }
  return currentApiUrl;
};

export const getApiUrl = (): string => currentApiUrl;

export const setApiUrl = async (url: string): Promise<void> => {
  let cleanUrl = url.trim();
  if (!cleanUrl.startsWith('http://') && !cleanUrl.startsWith('https://')) {
    cleanUrl = `http://${cleanUrl}`;
  }
  cleanUrl = cleanUrl.replace(/\/+$/, '');
  currentApiUrl = cleanUrl;
  try {
    await AsyncStorage.setItem(STORAGE_KEY_API_URL, cleanUrl);
  } catch (e) {
    console.error('Error saving API URL:', e);
  }
};

const STORAGE_KEY_UNLOCKED_GAMES = '@samsukh_unlocked_games_';

export async function getUnlockedGamesForStudent(studentId: string = 'student_001'): Promise<string[]> {
  try {
    const raw = await AsyncStorage.getItem(`${STORAGE_KEY_UNLOCKED_GAMES}${studentId}`);
    if (raw) {
      const list = JSON.parse(raw);
      if (Array.isArray(list)) return list;
    }
  } catch (e) {
    console.error('Error fetching unlocked games:', e);
  }
  return [];
}

export async function isGameUnlockedForStudent(studentId: string = 'student_001', lessonId: string): Promise<boolean> {
  const list = await getUnlockedGamesForStudent(studentId);
  return list.includes(lessonId);
}

export async function unlockGameForStudent(studentId: string = 'student_001', lessonId: string): Promise<string[]> {
  try {
    const currentList = await getUnlockedGamesForStudent(studentId);
    if (!currentList.includes(lessonId)) {
      const updated = [...currentList, lessonId];
      await AsyncStorage.setItem(`${STORAGE_KEY_UNLOCKED_GAMES}${studentId}`, JSON.stringify(updated));
      return updated;
    }
    return currentList;
  } catch (e) {
    console.error('Error saving unlocked game:', e);
    return [];
  }
}

export async function toggleGameUnlockForStudent(studentId: string = 'student_001', lessonId: string): Promise<boolean> {
  try {
    const currentList = await getUnlockedGamesForStudent(studentId);
    let updated: string[];
    let nowUnlocked: boolean;
    if (currentList.includes(lessonId)) {
      updated = currentList.filter(id => id !== lessonId);
      nowUnlocked = false;
    } else {
      updated = [...currentList, lessonId];
      nowUnlocked = true;
    }
    await AsyncStorage.setItem(`${STORAGE_KEY_UNLOCKED_GAMES}${studentId}`, JSON.stringify(updated));
    return nowUnlocked;
  } catch (e) {
    console.error('Error toggling game unlock:', e);
    return false;
  }
}

export interface ConceptItem {
  concept_id: string;
  name: string;
  objective: string;
  difficulty: string;
  question_count: number;
}

export interface LessonItem {
  lesson_id: string;
  class: number;
  subject: string;
  lesson_name: string;
  concepts: ConceptItem[];
  working_video_url?: string;
  working_video_title?: string;
}

export interface QuestionPayload {
  question_id: string;
  concept_id?: string;
  lesson_id?: string;
  question: string;
  question_type: string;
  options?: string[];
  hint?: string;
  difficulty: string;
  solving_video_url?: string;
  solving_video_title?: string;
}

export interface NextActivityResponse {
  student_id: string;
  activity_type: string;
  concept_id?: string;
  reason?: string;
  question?: QuestionPayload | null;
}

export interface AnswerResponsePayload {
  student_id: string;
  question_id: string;
  correctness: boolean;
  is_correct: boolean;
  feedback: string;
  mastery?: {
    accuracy: number;
    status: string;
  };
  next_activity?: {
    activity_type: string;
    concept_id?: string;
    question?: QuestionPayload;
  };
}

export interface WeakConcept {
  concept_id: string;
  concept_name: string;
  total_attempts: number;
  correct_attempts: number;
  incorrect_attempts: number;
  accuracy: number;
  status: string;
}

export interface DashboardSummary {
  student_id: string;
  total_attempts: number;
  correct_attempts: number;
  overall_accuracy: number;
  weak_concepts_count: number;
  weak_concepts: WeakConcept[];
  next_activity?: NextActivityResponse;
  total_lessons: number;
}

// ----------------------------------------------------
// Fallback Data for Expo Mobile scanner offline support
// ----------------------------------------------------
export const FALLBACK_LESSONS: LessonItem[] = [
  {
    lesson_id: '1.1',
    class: 1,
    subject: 'English',
    lesson_name: 'My First Day',
    working_video_url: 'https://www.youtube-nocookie.com/embed/CFrHNjV5yIs',
    working_video_title: 'My First Day — Animated Rhyme & Story Working Video',
    concepts: [
      { concept_id: 'C1', name: 'Action Words', objective: 'Identify movement verbs from the poem', difficulty: 'Easy', question_count: 3 },
      { concept_id: 'C2', name: 'Rhyming Words', objective: 'Pair rhyming words in poem', difficulty: 'Medium', question_count: 3 },
      { concept_id: 'C3', name: 'School Routine', objective: 'Understand school sequence & bell', difficulty: 'Easy', question_count: 3 },
      { concept_id: 'C4', name: 'Sight Words', objective: 'Recognize core vocabulary words', difficulty: 'Easy', question_count: 3 },
    ],
  },
  {
    lesson_id: '1.2',
    class: 1,
    subject: 'English',
    lesson_name: 'Clap Your Hands',
    working_video_url: 'https://www.youtube-nocookie.com/embed/tWe93wO0VmE',
    working_video_title: 'Clap Your Hands — Action Rhyme & Body Parts Working Video',
    concepts: [
      { concept_id: 'L1.2_C1', name: 'Number-Action Association', objective: 'Match numbers 1 to 5 with movements', difficulty: 'Easy', question_count: 3 },
      { concept_id: 'L1.2_C2', name: 'Body Parts & Actions', objective: 'Identify action verbs with body parts', difficulty: 'Easy', question_count: 3 },
      { concept_id: 'L1.2_C3', name: 'Rhyming Pairs', objective: 'Identify ending rhyming words', difficulty: 'Medium', question_count: 3 },
    ],
  },
  {
    lesson_id: '1.3',
    class: 1,
    subject: 'English',
    lesson_name: 'I Know My Alphabet',
    working_video_url: 'https://www.youtube-nocookie.com/embed/yZ8xMwVVZ2U',
    working_video_title: 'Alphabet Phonics & Letter Sounds Working Video',
    concepts: [
      { concept_id: 'L1.3_C1', name: 'Letter Recognition', objective: 'Identify capital & small letters A to Z', difficulty: 'Easy', question_count: 3 },
      { concept_id: 'L1.3_C2', name: 'Phonics & Letter Sounds', objective: 'Associate initial letter sounds with pictures', difficulty: 'Medium', question_count: 3 },
    ],
  },
  {
    lesson_id: '1.4',
    class: 1,
    subject: 'English',
    lesson_name: 'Let Us Read',
    working_video_url: 'https://www.youtube-nocookie.com/embed/UVHqQJATjKY',
    working_video_title: 'Sight Words & Word Families Solving Video',
    concepts: [
      { concept_id: 'L1.4_C1', name: 'Two-Letter Blends', objective: 'Read 2-letter sight words', difficulty: 'Easy', question_count: 3 },
    ],
  },
  {
    lesson_id: '1.5',
    class: 1,
    subject: 'English',
    lesson_name: 'Fun with Special Letters',
    working_video_url: 'https://www.youtube-nocookie.com/embed/9IoNM9nEpv4',
    working_video_title: 'Vowels Song (A, E, I, O, U) Working Video',
    concepts: [
      { concept_id: 'L1.5_C1', name: 'Vowels Identification', objective: 'Identify 5 vowel letters A, E, I, O, U', difficulty: 'Medium', question_count: 3 },
    ],
  },
  {
    lesson_id: '1.6',
    class: 1,
    subject: 'English',
    lesson_name: 'The Rainbow',
    working_video_url: 'https://www.youtube-nocookie.com/embed/EiYEy0rJm50',
    working_video_title: 'The Rainbow Colors & Sky Poem Working Video',
    concepts: [
      { concept_id: 'L1.6_C1', name: 'Rainbow Colors', objective: 'Identify 7 rainbow colors in sky', difficulty: 'Easy', question_count: 3 },
    ],
  },
];

export const FALLBACK_QUESTIONS: QuestionPayload[] = [
  // Lesson 1.1 Questions
  {
    question_id: 'Q1_C1',
    concept_id: 'C1',
    lesson_id: '1.1',
    question: "What action is paired with 'walk' in the second stanza? ('See me walk, See me ___')",
    question_type: 'Multiple Choice',
    options: ['grin', 'run', 'jump', 'sleep'],
    hint: 'It means to smile broadly.',
    difficulty: 'Easy',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/CFrHNjV5yIs',
    solving_video_title: 'Solving Video: Action Words (walk & grin)',
  },
  {
    question_id: 'Q2_C1',
    concept_id: 'C1',
    lesson_id: '1.1',
    question: 'Which two actions are mentioned in the first line and second line of the poem?',
    question_type: 'Short Answer',
    hint: 'They are fast movements shown on the path (skip, run).',
    difficulty: 'Medium',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/CFrHNjV5yIs',
    solving_video_title: 'Solving Video: Action Words (skip & run)',
  },
  {
    question_id: 'Q3_C1',
    concept_id: 'C1',
    lesson_id: '1.1',
    question: "Read aloud the action word that begins with the letter 'j' in the poem.",
    question_type: 'Voice Answer',
    hint: "Starts with 'j'. (jump)",
    difficulty: 'Easy',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/CFrHNjV5yIs',
    solving_video_title: 'Solving Video: Voice Pronunciation for Jump',
  },
  {
    question_id: 'Q1_C2',
    concept_id: 'C2',
    lesson_id: '1.1',
    question: "Which word in the poem rhymes with 'play'?",
    question_type: 'Multiple Choice',
    options: ['hurray', 'bell', 'grin', 'run'],
    hint: "It ends with the same sound as 'play' and Grade One.",
    difficulty: 'Easy',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/C3c8fzbsfOE',
    solving_video_title: 'Solving Video: Rhyming Words (play & hurray)',
  },
  {
    question_id: 'Q2_C2',
    concept_id: 'C2',
    lesson_id: '1.1',
    question: "Complete the rhyming pair from the poem: 'grin' and '___'.",
    question_type: 'Short Answer',
    hint: "'When the bell rings, I go ___.'",
    difficulty: 'Medium',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/C3c8fzbsfOE',
    solving_video_title: 'Solving Video: Rhyming Pairs (grin & in)',
  },
  {
    question_id: 'Q3_C2',
    concept_id: 'C2',
    lesson_id: '1.1',
    question: "Say aloud the word that rhymes with 'run' in stanza one.",
    question_type: 'Voice Answer',
    hint: "'I'm going to school like ___.'",
    difficulty: 'Medium',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/C3c8fzbsfOE',
    solving_video_title: 'Solving Video: Voice Solution (run & everyone)',
  },

  // Lesson 1.2 Questions
  {
    question_id: 'Q1_L1.2_C1',
    concept_id: 'L1.2_C1',
    lesson_id: '1.2',
    question: "What action should you do when the rhyme says 'one'?",
    question_type: 'Multiple Choice',
    options: ['Clap your hands and jump up once', 'Nod your head and buckle your shoe', 'Turn around and dive', 'Sit down quietly'],
    hint: 'It is the first action in the poem.',
    difficulty: 'Easy',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/C3c8fzbsfOE',
    solving_video_title: 'Solving Video: Lesson 1.2 Action Matching',
  },
  {
    question_id: 'Q2_L1.2_C1',
    concept_id: 'L1.2_C1',
    lesson_id: '1.2',
    question: "What do you do when the rhyme says 'two'?",
    question_type: 'Short Answer',
    hint: 'It involves moving your head and fixing footwear (Nod head & buckle shoe).',
    difficulty: 'Medium',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/C3c8fzbsfOE',
    solving_video_title: 'Solving Video: Action for number two',
  },
  {
    question_id: 'Q1_L1.2_C2',
    concept_id: 'L1.2_C2',
    lesson_id: '1.2',
    question: 'What body part do you touch when you stamp your foot?',
    question_type: 'Multiple Choice',
    options: ['knee', 'hands', 'ears', 'eyes'],
    hint: 'It is part of your leg.',
    difficulty: 'Easy',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/C3c8fzbsfOE',
    solving_video_title: 'Solving Video: Body Parts & Actions',
  },

  // Lesson 1.3 Questions
  {
    question_id: 'Q1_L1.3_C1',
    concept_id: 'L1.3_C1',
    lesson_id: '1.3',
    question: "Which small letter matches with capital letter 'B'?",
    question_type: 'Multiple Choice',
    options: ['b', 'd', 'p', 'q'],
    hint: 'It is written right beside capital B.',
    difficulty: 'Easy',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/75p-N9YKqNo',
    solving_video_title: 'Solving Video: Capital & Small Alphabet Match',
  },
  {
    question_id: 'Q2_L1.3_C1',
    concept_id: 'L1.3_C1',
    lesson_id: '1.3',
    question: "Which letter pair comes right after 'Kk'?",
    question_type: 'Short Answer',
    hint: 'Shown with a lemon picture (Ll).',
    difficulty: 'Medium',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/75p-N9YKqNo',
    solving_video_title: 'Solving Video: Phonics Order Ll',
  },

  // Lesson 1.4 Questions
  {
    question_id: 'Q1_L1.4_C1',
    concept_id: 'L1.4_C1',
    lesson_id: '1.4',
    question: "Which 2-letter word is spelled 'w-e'?",
    question_type: 'Multiple Choice',
    options: ['we', 'me', 'he', 'be'],
    hint: 'It starts with letter w.',
    difficulty: 'Easy',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/BELlZKpi1Zs',
    solving_video_title: 'Solving Video: 2-Letter Sight Words',
  },

  // Lesson 1.5 Questions
  {
    question_id: 'Q1_L1.5_C1',
    concept_id: 'L1.5_C1',
    lesson_id: '1.5',
    question: 'Which group contains the 5 special vowel letters?',
    question_type: 'Multiple Choice',
    options: ['a, e, i, o, u', 'b, c, d, f, g', 'x, y, z', 'p, q, r, s, t'],
    hint: 'They are the special musical letters of the alphabet.',
    difficulty: 'Medium',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/arQn_aON0-0',
    solving_video_title: 'Solving Video: The 5 Vowels (A E I O U)',
  },

  // Lesson 1.6 Questions
  {
    question_id: 'Q1_L1.6_C1',
    concept_id: 'L1.6_C1',
    lesson_id: '1.6',
    question: 'Which rainbow colour is the colour of the clear sky?',
    question_type: 'Multiple Choice',
    options: ['Blue', 'Red', 'Yellow', 'Green'],
    hint: 'Look up on a sunny day.',
    difficulty: 'Easy',
    solving_video_url: 'https://www.youtube-nocookie.com/embed/tRNy2i75tCc',
    solving_video_title: 'Solving Video: Rainbow Colors in Sky',
  },
];


// ------------------------------------------------------------------ network helpers
// The hosted backend can take several seconds to wake up, so requests get a generous timeout and one
// automatic retry. Writes carry a client_ref (unique per answer / game round) so a retried request is
// saved only once by the server.
const REQUEST_TIMEOUT_MS = 20000;

async function fetchWithTimeout(url: string, options: RequestInit = {}, timeoutMs: number = REQUEST_TIMEOUT_MS): Promise<Response> {
  const controller = new AbortController();
  const id = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(id);
  }
}

const isRetryableStatus = (status: number) => status === 0 || status === 502 || status === 503 || status === 504;

class RequestError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

/** GET or POST JSON with one retry on network errors / gateway errors. Throws RequestError. */
async function requestJson<T = any>(path: string, body?: any, retries = 1): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    let status = 0;
    try {
      const res = await fetchWithTimeout(`${getApiUrl()}${path}`, body === undefined ? {} : {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      status = res.status;
      const data = await res.json().catch(() => null);
      if (res.ok) return data as T;
      if (!isRetryableStatus(status) || attempt >= retries) {
        const detail = data?.detail;
        throw new RequestError(typeof detail === 'string' ? detail : `Request failed (HTTP ${status})`, status);
      }
    } catch (err: any) {
      if (err instanceof RequestError) throw err;
      if (attempt >= retries) {
        throw new RequestError("Can't reach the LearnVerse server. Please check your internet connection and try again.", 0);
      }
    }
    await new Promise((r) => setTimeout(r, 800 * (attempt + 1)));
  }
}

/** Unique id for one answer / game round (sent as client_ref). */
export function newClientRef(): string {
  const rand = Math.random().toString(36).slice(2, 12);
  return `lv-${Date.now().toString(36)}-${rand}`;
}

// The same submission retried by the student (after a failed request) keeps its client_ref, so it is
// never saved twice; once the server has confirmed it, a later identical answer is a new attempt.
const pendingRefs = new Map<string, string>();
function refFor(key: string): string {
  let ref = pendingRefs.get(key);
  if (!ref) {
    ref = newClientRef();
    pendingRefs.set(key, ref);
  }
  return ref;
}

// ------------------------------------------------------------------ offline outbox
// Answers and game results that could not reach the server (no network / server waking up) are kept on
// the device and sent again later, so a student's work is not lost. Each keeps its client_ref.
const OUTBOX_KEY = '@learnverse_outbox_v1';
const OUTBOX_LIMIT = 300;
interface OutboxItem { path: string; body: any; queuedAt: number }
let flushing: Promise<number> | null = null;

async function readOutbox(): Promise<OutboxItem[]> {
  try {
    const raw = await AsyncStorage.getItem(OUTBOX_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

async function queueOutbox(path: string, body: any): Promise<void> {
  try {
    const items = await readOutbox();
    if (items.some((i) => i.body?.client_ref && i.body.client_ref === body.client_ref)) return;
    items.push({ path, body, queuedAt: Date.now() });
    await AsyncStorage.setItem(OUTBOX_KEY, JSON.stringify(items.slice(-OUTBOX_LIMIT)));
  } catch (e) {
    console.warn('Could not keep unsent work on this device:', e);
  }
}

/** Send work saved while offline. Returns how many items were delivered. Safe to call any time. */
export function flushOutbox(): Promise<number> {
  if (flushing) return flushing;
  flushing = (async () => {
    let sent = 0;
    try {
      let items = await readOutbox();
      while (items.length) {
        const item = items[0];
        try {
          await requestJson(item.path, item.body, 0);
          sent++;
        } catch (err: any) {
          // A 4xx means the server will never accept it (e.g. the question was removed): drop it.
          // Anything else (offline, server error) — stop and try again later.
          if (!(err instanceof RequestError) || err.status === 0 || err.status >= 500) break;
        }
        items = items.slice(1);
        await AsyncStorage.setItem(OUTBOX_KEY, JSON.stringify(items));
      }
    } catch (e) {
      console.warn('Outbox flush failed:', e);
    } finally {
      flushing = null;
    }
    return sent;
  })();
  return flushing;
}

/** POST a write; on a network/server failure keep it in the outbox (when queueOnFailure) and rethrow. */
async function postWrite<T = any>(path: string, body: any, queueOnFailure: boolean): Promise<T> {
  try {
    const data = await requestJson<T>(path, body);
    flushOutbox();
    return data;
  } catch (err: any) {
    if (queueOnFailure && err instanceof RequestError && (err.status === 0 || err.status >= 500)) {
      await queueOutbox(path, body);
    }
    throw err;
  }
}

// 1. Fetch lessons
export async function getLessons(): Promise<LessonItem[]> {
  try {
    const data = await requestJson<{ lessons: LessonItem[] }>('/lessons?subject=English');
    return data.lessons && data.lessons.length > 0 ? data.lessons : FALLBACK_LESSONS;
  } catch (err) {
    console.warn('Expo API offline fallback activated for getLessons:', err);
    return FALLBACK_LESSONS;
  }
}

// 2. Fetch dashboard summary (null when the server cannot be reached — never invented numbers)
export async function getDashboardSummary(studentId: string = 'student_001'): Promise<DashboardSummary | null> {
  try {
    return await requestJson<DashboardSummary>(`/dashboard-summary/${encodeURIComponent(studentId)}`);
  } catch (err) {
    console.warn('getDashboardSummary failed:', err);
    return null;
  }
}

// 3. Get next question
// 3. Get next question with anti-repetition filter
export async function getNextQuestion(
  studentId: string = 'student_001',
  lessonId?: string,
  excludeQuestionIds: string[] = []
): Promise<NextActivityResponse | null> {
  const excludeParam = excludeQuestionIds.length ? `exclude=${encodeURIComponent(excludeQuestionIds.join(','))}` : '';
  const params = [lessonId ? `lesson_id=${encodeURIComponent(lessonId)}` : '', excludeParam].filter(Boolean).join('&');
  // Throws when the server cannot be reached, so the screen can show a real error and a retry.
  const data = await requestJson<NextActivityResponse>(
    `/next-question/${encodeURIComponent(studentId)}${params ? `?${params}` : ''}`);
  if (data && data.question && excludeQuestionIds.includes(data.question.question_id)) {
    const unattempted = FALLBACK_QUESTIONS.filter(
      (fq) => (!lessonId || fq.lesson_id === lessonId) && !excludeQuestionIds.includes(fq.question_id)
    );
    if (unattempted.length > 0) {
      return {
        student_id: studentId,
        activity_type: 'adaptive',
        concept_id: unattempted[0].concept_id,
        question: unattempted[0],
      };
    }
    return {
      student_id: studentId,
      activity_type: 'lesson_completed',
      reason: 'Awesome job! You have answered all available questions for this lesson!',
      question: null,
    };
  }
  return data;
}

// 4. Submit student answer. The server grades and saves it; on failure a real error is thrown.
// With keepIfOffline, an answer that could not be sent is kept on the device and sent later.
export async function submitStudentAnswer(
  studentId: string,
  questionId: string,
  studentAnswer: string,
  lessonId?: string,
  options: { keepIfOffline?: boolean } = {}
): Promise<AnswerResponsePayload> {
  const key = `${studentId}|${questionId}|${studentAnswer}|${lessonId || ''}`;
  const body = {
    student_id: studentId,
    question_id: questionId,
    student_answer: studentAnswer,
    lesson_id: lessonId,
    client_ref: refFor(key),
  };
  try {
    const data = await postWrite<AnswerResponsePayload>('/answer', body, !!options.keepIfOffline);
    pendingRefs.delete(key);
    return data;
  } catch (err) {
    if (options.keepIfOffline) pendingRefs.delete(key); // queued with its ref; the next try is a new answer
    throw err;
  }
}

// 5. Fetch weak concepts
export async function getWeakConcepts(studentId: string = 'student_001'): Promise<WeakConcept[]> {
  try {
    const data = await requestJson<{ weak_concepts: WeakConcept[] }>(`/weak-concepts/${encodeURIComponent(studentId)}`);
    return data.weak_concepts || [];
  } catch (err) {
    console.warn('getWeakConcepts failed:', err);
    return [];
  }
}

// 6. Game Attempts Persistence & Mastery Integration
export interface ChallengeDetailPayload {
  challenge_index: number;
  question_id?: string;
  concept_id?: string;
  student_answer?: string;
  is_correct: boolean;
  attempts_count: number;
}

export interface GameAttemptPayload {
  student_id: string;
  game_id: string;
  lesson_id?: string;
  score: number;
  stars: number;
  completed_challenges: number;
  total_challenges: number;
  is_completed?: boolean;
  challenges?: ChallengeDetailPayload[];
  record_mastery?: boolean;
  client_ref?: string;
}

export interface GameAttemptRecord {
  game_attempt_id: number;
  student_id: string;
  game_id: string;
  lesson_id: string;
  score: number;
  stars: number;
  completed_challenges: number;
  total_challenges: number;
  is_completed: boolean;
  details?: any;
  created_at: string;
  mastery_attempts_recorded?: number;
}

const STORAGE_KEY_GAME_ATTEMPTS = '@samsukh_game_attempts_';

async function cacheLocalGameAttempt(studentId: string, record: GameAttemptRecord): Promise<void> {
  try {
    const key = `${STORAGE_KEY_GAME_ATTEMPTS}${studentId}`;
    const raw = await AsyncStorage.getItem(key);
    const list: GameAttemptRecord[] = raw ? JSON.parse(raw) : [];
    list.unshift(record);
    await AsyncStorage.setItem(key, JSON.stringify(list.slice(0, 50)));
  } catch (e) {
    console.error('Error caching game attempt locally:', e);
  }
}

export async function saveGameAttempt(payload: GameAttemptPayload): Promise<GameAttemptRecord> {
  const fallbackRecord: GameAttemptRecord = {
    game_attempt_id: Date.now(),
    student_id: payload.student_id,
    game_id: payload.game_id,
    lesson_id: payload.lesson_id || '1.1',
    score: payload.score,
    stars: payload.stars,
    completed_challenges: payload.completed_challenges,
    total_challenges: payload.total_challenges,
    is_completed: payload.is_completed ?? true,
    details: payload.challenges,
    created_at: new Date().toISOString(),
  };

  const body = { ...payload, client_ref: payload.client_ref || newClientRef() };
  try {
    const data = await postWrite<GameAttemptRecord>('/game/save-attempt', body, true);
    await cacheLocalGameAttempt(payload.student_id, data);
    return data;
  } catch (err) {
    // Kept in the outbox (when the server could not be reached) and sent again later.
    console.warn('Game result not saved yet, will retry:', err);
  }

  await cacheLocalGameAttempt(payload.student_id, fallbackRecord);
  return fallbackRecord;
}

export async function getGameAttempts(
  studentId: string = 'student_001',
  gameId?: string
): Promise<GameAttemptRecord[]> {
  try {
    const path = gameId
      ? `/game/attempts/${encodeURIComponent(studentId)}?game_id=${encodeURIComponent(gameId)}`
      : `/game/attempts/${encodeURIComponent(studentId)}`;
    const data = await requestJson<{ attempts: GameAttemptRecord[] }>(path);
    if (Array.isArray(data.attempts)) return data.attempts;
  } catch (err) {
    console.warn('Backend getGameAttempts offline, reading from local cache:', err);
  }

  try {
    const key = `${STORAGE_KEY_GAME_ATTEMPTS}${studentId}`;
    const raw = await AsyncStorage.getItem(key);
    if (raw) {
      const list: GameAttemptRecord[] = JSON.parse(raw);
      if (gameId) return list.filter((a) => a.game_id === gameId);
      return list;
    }
  } catch (e) {
    console.error('Error reading local game attempts:', e);
  }
  return [];
}


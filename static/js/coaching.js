/**
 * Phase 6: Private client-side delivery coaching & MediaPipe FaceLandmarker looking-away tracker.
 *
 * Strict ethical & privacy guarantees:
 * - NO emotion detection (MediaPipe blendshapes explicitly disabled).
 * - NO scoring or penalizing of stuttering (hyphenated sound repetitions like "t-t-test"
 *   and immediate word repetitions like "we we" are explicitly ignored).
 * - ZERO stored audio or video (frames are processed in memory and discarded immediately).
 * - Delivery notes remain strictly on the employee's own screen.
 */

// Multilingual filler words (English, Hindi, Marathi)
const FILLER_REGEX = /\b(?:um+|uh+|er+|ah+|basically|actually|you know|sort of|kind of|matlab|actually)\b|(?:मतलब|म्हणजे|अं+|हं+)/giu;

// Deliberate phrase restarts / self-corrections (NOT stuttering!)
const RESTART_REGEX = /\b(?:sorry,?\s+let me (?:rephrase|restart|start over|correct)|let me start (?:again|over)|wait,?\s+(?:actually|let me)|i mean,?\s+let me|scratch that)\b|(?:माफ करा,?\s*पुन्हा|सॉरी,?\s*फिर से|परत सांगतो|फिर से बोलता)/giu;

// Strip disfluency/stutter repetitions BEFORE any analysis so stuttering is NEVER penalized
const STUTTER_HYPHEN_RE = /\b([A-Za-z]{1,3})-(?:\1-)*([A-Za-z]+)/gi;
const STUTTER_REPEAT_WORD_RE = /\b([A-Za-z\u0900-\u097f]+)(?:\s+\1){1,4}\b/giu;

/**
 * Analyze pitch transcript for filler words and deliberate restarts while
 * strictly ignoring stuttering/sound repetitions.
 * @param {string} text
 */
export function analyzeDeliveryText(text) {
  const raw = (text || '').trim();
  if (!raw) {
    return { wordCount: 0, fillerCount: 0, fillersFound: [], restartCount: 0 };
  }

  // Normalize away stutter repetitions so they NEVER inflate restarts or fillers
  const stutterNeutralized = raw
    .replace(STUTTER_HYPHEN_RE, '$2')
    .replace(STUTTER_REPEAT_WORD_RE, '$1');

  const words = stutterNeutralized.split(/\s+/).filter(Boolean);
  const fillerMatches = stutterNeutralized.match(FILLER_REGEX) || [];
  const restartMatches = stutterNeutralized.match(RESTART_REGEX) || [];

  return {
    wordCount: words.length,
    fillerCount: fillerMatches.length,
    fillersFound: fillerMatches.slice(0, 12),
    restartCount: restartMatches.length,
  };
}

/**
 * Estimate approximate head yaw and pitch (degrees) strictly from 5 structural face landmarks:
 * #1 nose tip, #234 left cheek/ear edge, #454 right cheek/ear edge, #10 forehead, #152 chin.
 * Uses ZERO blendshapes and ZERO emotion classification.
 * @param {Array<{x: number, y: number, z?: number}>} landmarks
 */
export function estimateHeadPoseFromLandmarks(landmarks) {
  if (!Array.isArray(landmarks) || landmarks.length < 455) {
    return null;
  }
  const nose = landmarks[1];
  const leftEdge = landmarks[234];
  const rightEdge = landmarks[454];
  const forehead = landmarks[10];
  const chin = landmarks[152];
  if (!nose || !leftEdge || !rightEdge || !forehead || !chin) return null;

  const faceWidth = Math.max(0.01, Math.abs(rightEdge.x - leftEdge.x));
  const midX = (leftEdge.x + rightEdge.x) / 2;
  // Normalized horizontal nose offset in [-1, 1] -> approximate yaw degrees
  const yawDeg = ((nose.x - midX) / (faceWidth * 0.5)) * 45;

  const faceHeight = Math.max(0.01, Math.abs(chin.y - forehead.y));
  const midY = (forehead.y + chin.y) / 2;
  const pitchDeg = ((nose.y - midY) / (faceHeight * 0.5)) * 35;

  return {
    yawDeg: Math.round(yawDeg * 10) / 10,
    pitchDeg: Math.round(pitchDeg * 10) / 10,
  };
}

/**
 * Pure testable state machine for tracking looking-away episodes.
 */
export class LookingAwayTracker {
  /**
   * @param {object} [opts]
   * @param {number} [opts.yawThresholdDeg=28]
   * @param {number} [opts.pitchThresholdDeg=22]
   * @param {number} [opts.episodeMs=2500] Continuous looking-away duration counted as 1 episode
   */
  constructor({ yawThresholdDeg = 28, pitchThresholdDeg = 22, episodeMs = 2500 } = {}) {
    this.yawThresholdDeg = yawThresholdDeg;
    this.pitchThresholdDeg = pitchThresholdDeg;
    this.episodeMs = episodeMs;
    this.reset();
  }

  reset() {
    this.totalSamples = 0;
    this.engagedSamples = 0;
    this.lookingAwayCount = 0;
    this.lookingAwayMs = 0;
    this.awayStartMs = null;
    this.currentEpisodeCounted = false;
    this.lastSampleMs = null;
    this.currentlyAway = false;
  }

  /**
   * Feed a head pose sample (or null when face is out of frame) at timestamp `nowMs`.
   * @param {{yawDeg: number, pitchDeg: number} | null} pose
   * @param {number} nowMs
   */
  pushPose(pose, nowMs) {
    const dt = this.lastSampleMs !== null ? Math.max(0, nowMs - this.lastSampleMs) : 0;
    this.lastSampleMs = nowMs;
    this.totalSamples += 1;

    const isAway =
      pose === null ||
      Math.abs(pose.yawDeg) > this.yawThresholdDeg ||
      Math.abs(pose.pitchDeg) > this.pitchThresholdDeg;

    this.currentlyAway = isAway;
    if (isAway) {
      this.lookingAwayMs += dt;
      if (this.awayStartMs === null) {
        this.awayStartMs = nowMs;
        this.currentEpisodeCounted = false;
      } else if (!this.currentEpisodeCounted && nowMs - this.awayStartMs >= this.episodeMs) {
        this.lookingAwayCount += 1;
        this.currentEpisodeCounted = true;
      }
    } else {
      this.engagedSamples += 1;
      this.awayStartMs = null;
      this.currentEpisodeCounted = false;
    }
  }

  getStats() {
    const eyeContactPct = this.totalSamples
      ? Math.round((this.engagedSamples / this.totalSamples) * 100)
      : null;
    return {
      lookingAwayCount: this.lookingAwayCount,
      lookingAwaySeconds: Math.round((this.lookingAwayMs / 1000) * 10) / 10,
      eyeContactPercent: eyeContactPct,
      currentlyAway: this.currentlyAway,
    };
  }
}

/**
 * Browser MediaPipe FaceLandmarker wrapper (100% local, served from /vendor/mediapipe).
 * Explicitly sets outputFaceBlendshapes: false to guarantee zero emotion detection.
 */
export class LocalMediaPipeGazeMonitor {
  constructor(videoEl, tracker, onStatus = () => {}) {
    this.videoEl = videoEl;
    this.tracker = tracker;
    this.onStatus = onStatus;
    this.landmarker = null;
    this.timer = null;
    this.running = false;
  }

  async start() {
    if (this.running) return;
    this.onStatus('Loading local MediaPipe FaceLandmarker (no emotion detection)…');
    const mp = await import('/vendor/mediapipe/vision_bundle.mjs');
    const vision = await mp.FilesetResolver.forVisionTasks('/vendor/mediapipe/wasm');
    this.landmarker = await mp.FaceLandmarker.createFromOptions(vision, {
      baseOptions: {
        modelAssetPath: '/vendor/mediapipe/face_landmarker.task',
        delegate: 'CPU',
      },
      runningMode: 'VIDEO',
      numFaces: 1,
      outputFaceBlendshapes: false,
      outputFacialTransformationMatrixes: false,
    });
    this.running = true;
    this.onStatus('Camera active (local gaze check only · no emotion detection · nothing recorded).');

    let lastVideoTime = -1;
    this.timer = setInterval(() => {
      if (!this.running || !this.landmarker || !this.videoEl || this.videoEl.readyState < 2) return;
      if (this.videoEl.currentTime === lastVideoTime) return;
      lastVideoTime = this.videoEl.currentTime;
      const now = performance.now();
      try {
        const res = this.landmarker.detectForVideo(this.videoEl, now);
        const lms = res?.faceLandmarks?.[0] || null;
        const pose = lms ? estimateHeadPoseFromLandmarks(lms) : null;
        this.tracker.pushPose(pose, now);
      } catch (_) {}
    }, 250);
  }

  stop() {
    this.running = false;
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
    if (this.landmarker) {
      try { this.landmarker.close(); } catch (_) {}
      this.landmarker = null;
    }
  }
}

/**
 * Format private delivery coaching notes (visible ONLY on the employee's screen).
 */
export function buildPrivateDeliveryNotes({ audioStats, textStats, gazeStats, spokenWords }) {
  const wpm = audioStats.speakingSeconds > 2
    ? Math.round((spokenWords / audioStats.speakingSeconds) * 60)
    : null;
  let paceNote = 'Use local mic to measure speaking pace.';
  if (wpm !== null) {
    if (wpm > 175) paceNote = `${wpm} WPM (a bit fast — slow down around technical architecture details).`;
    else if (wpm < 95) paceNote = `${wpm} WPM (calm pace — keep transitions crisp).`;
    else paceNote = `${wpm} WPM (clear, balanced conversational pace).`;
  }

  return {
    privateOnly: true,
    longPauses: audioStats.longPauses,
    fillerCount: textStats.fillerCount,
    fillersFound: textStats.fillersFound,
    restartCount: textStats.restartCount,
    wpm,
    paceNote,
    lookingAwayCount: gazeStats ? gazeStats.lookingAwayCount : null,
    lookingAwaySeconds: gazeStats ? gazeStats.lookingAwaySeconds : null,
    eyeContactPercent: gazeStats ? gazeStats.eyeContactPercent : null,
    policyNote: 'Private to you only · No emotion detection · No stutter scoring · No audio or video stored.',
  };
}

/**
 * Audio-level silence & pause detector + SpeechRecognition auto-restart controller.
 *
 * Fixes Bug 4:
 * - Measures acoustic silence from actual microphone RMS amplitude instead of gaps
 *   between finalized speech results (so long continuous sentences NEVER count as pauses).
 * - Automatically restarts browser SpeechRecognition when it stops prematurely,
 *   stopping only when the user explicitly stops the mic.
 */

export class AudioPauseTracker {
  /**
   * @param {object} [opts]
   * @param {number} [opts.silenceThreshold=0.015] RMS threshold below which frame is silent
   * @param {number} [opts.longPauseMs=3000] Continuous silent duration (ms) counted as 1 long pause
   */
  constructor({ silenceThreshold = 0.015, longPauseMs = 3000 } = {}) {
    this.silenceThreshold = silenceThreshold;
    this.longPauseMs = longPauseMs;
    this.reset();
  }

  reset() {
    this.hasSpoken = false;
    this.inSilence = false;
    this.silenceStartMs = null;
    this.currentSilenceCounted = false;
    this.longPauses = 0;
    this.speakingMs = 0;
    this.lastSampleMs = null;
  }

  /**
   * Compute RMS amplitude from Float32 time-domain samples in [-1, 1].
   * @param {Float32Array|number[]} samples
   * @returns {number}
   */
  static computeRms(samples) {
    if (!samples || samples.length === 0) return 0;
    let sumSq = 0;
    for (let i = 0; i < samples.length; i++) {
      const v = samples[i];
      sumSq += v * v;
    }
    return Math.sqrt(sumSq / samples.length);
  }

  /**
   * Feed an RMS level sample observed at timestamp `nowMs`.
   * A long pause is counted only AFTER the speaker has started speaking and
   * stays acoustically silent for >= `longPauseMs` before speaking again (or while silent).
   * @param {number} rms
   * @param {number} nowMs
   */
  pushRms(rms, nowMs) {
    const dt = this.lastSampleMs !== null ? Math.max(0, nowMs - this.lastSampleMs) : 0;
    this.lastSampleMs = nowMs;

    const isSpeech = rms >= this.silenceThreshold;
    if (isSpeech) {
      this.hasSpoken = true;
      this.speakingMs += dt;
      this.inSilence = false;
      this.silenceStartMs = null;
      this.currentSilenceCounted = false;
    } else if (this.hasSpoken) {
      if (!this.inSilence) {
        this.inSilence = true;
        this.silenceStartMs = nowMs;
        this.currentSilenceCounted = false;
      } else if (!this.currentSilenceCounted && nowMs - this.silenceStartMs >= this.longPauseMs) {
        this.longPauses += 1;
        this.currentSilenceCounted = true;
      }
    }
  }

  getStats() {
    return {
      longPauses: this.longPauses,
      speakingSeconds: this.speakingMs / 1000,
    };
  }
}

export class ResilientSpeechController {
  /**
   * Wraps SpeechRecognition with automatic restart when the browser stops recognition
   * unexpectedly (e.g. Chrome's ~60s timeout or `no-speech` error).
   *
   * @param {object} opts
   * @param {() => any} opts.createRecognition Factory returning a SpeechRecognition instance
   * @param {(text: string, isFinal: boolean) => void} opts.onTranscript
   * @param {(status: string) => void} [opts.onStatus]
   * @param {(errMsg: string) => void} [opts.onError]
   * @param {number} [opts.restartDelayMs=250]
   */
  constructor({ createRecognition, onTranscript, onStatus = () => {}, onError = () => {}, restartDelayMs = 250 }) {
    this.createRecognition = createRecognition;
    this.onTranscript = onTranscript;
    this.onStatus = onStatus;
    this.onError = onError;
    this.restartDelayMs = restartDelayMs;

    this.active = false;
    this.userStopped = false;
    this.rec = null;
    this.restartTimer = null;
    this.restartCount = 0;
    this.lang = 'en-IN';
  }

  start(lang = 'en-IN') {
    this.lang = lang;
    this.userStopped = false;
    this.active = true;
    this.restartCount = 0;
    this._startInstance();
  }

  _startInstance() {
    if (!this.active || this.userStopped) return;
    const rec = this.createRecognition();
    this.rec = rec;
    rec.lang = this.lang;
    rec.continuous = true;
    rec.interimResults = true;

    rec.onresult = (event) => {
      let interim = '';
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const res = event.results[i];
        const transcript = res[0]?.transcript || '';
        if (res.isFinal) {
          this.onTranscript(transcript, true);
        } else {
          interim += transcript;
        }
      }
      if (interim) {
        this.onTranscript(interim, false);
      }
    };

    rec.onerror = (event) => {
      const code = event?.error || 'unknown';
      if (code === 'not-allowed' || code === 'service-not-allowed' || code === 'audio-capture') {
        this.userStopped = true;
        this.active = false;
        this.onError(`Microphone unavailable (${code}). You can type your pitch instead.`);
      } else if (code !== 'no-speech' && code !== 'aborted') {
        this.onStatus(`Speech recognition paused (${code}); restarting…`);
      }
    };

    rec.onend = () => {
      this.rec = null;
      if (this.active && !this.userStopped) {
        this.restartCount += 1;
        this.onStatus('Speech recognition auto-restarting…');
        this.restartTimer = setTimeout(() => {
          this.restartTimer = null;
          this._startInstance();
        }, this.restartDelayMs);
      } else {
        this.onStatus('Microphone stopped.');
      }
    };

    try {
      rec.start();
    } catch (err) {
      if (this.active && !this.userStopped) {
        this.restartTimer = setTimeout(() => this._startInstance(), this.restartDelayMs * 2);
      }
    }
  }

  stop() {
    this.userStopped = true;
    this.active = false;
    if (this.restartTimer) {
      clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }
    if (this.rec) {
      try {
        this.rec.stop();
      } catch (_) {}
      this.rec = null;
    }
  }
}

/**
 * Manage per-section pitch drafts cleanly (Bug 3).
 * Switching sections saves outgoing draft and loads incoming draft (or clears to "").
 */
export class SectionDraftStore {
  constructor(storage = null) {
    this.storage = storage;
    this.memory = {};
  }

  _key(projectId, section) {
    return `pitch_draft:${projectId || 'default'}:${section}`;
  }

  save(projectId, section, text) {
    const key = this._key(projectId, section);
    this.memory[key] = text;
    try {
      this.storage?.setItem(key, text);
    } catch (_) {}
  }

  load(projectId, section) {
    const key = this._key(projectId, section);
    if (Object.prototype.hasOwnProperty.call(this.memory, key)) {
      return this.memory[key];
    }
    try {
      const val = this.storage?.getItem(key);
      if (typeof val === 'string') {
        this.memory[key] = val;
        return val;
      }
    } catch (_) {}
    return '';
  }

  clear(projectId, section) {
    this.save(projectId, section, '');
  }
}

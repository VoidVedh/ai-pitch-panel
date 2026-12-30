import assert from 'node:assert/strict';
import test from 'node:test';
import { AudioPauseTracker, ResilientSpeechController, SectionDraftStore } from '../static/js/audio_metrics.js';

test('Bug 4a: Long continuous speech (10s without silence) counts 0 pauses even if transcript finalizes late', () => {
  const tracker = new AudioPauseTracker({ silenceThreshold: 0.015, longPauseMs: 3000 });
  // Simulate 10 seconds of continuous speaking (RMS = 0.08 every 100ms)
  for (let t = 0; t <= 10000; t += 100) {
    tracker.pushRms(0.08, t);
  }
  const stats = tracker.getStats();
  assert.equal(stats.longPauses, 0);
  assert.ok(stats.speakingSeconds >= 9.9);
});

test('Bug 4b: Actual acoustic silence >= 3s between speech counts as exactly 1 long pause', () => {
  const tracker = new AudioPauseTracker({ silenceThreshold: 0.015, longPauseMs: 3000 });
  // 2s initial silence BEFORE speaking should NOT count as a pause
  for (let t = 0; t < 4000; t += 100) tracker.pushRms(0.001, t);
  assert.equal(tracker.getStats().longPauses, 0);

  // Speak for 2s
  for (let t = 4000; t < 6000; t += 100) tracker.pushRms(0.06, t);
  assert.equal(tracker.getStats().longPauses, 0);

  // Continuous silence for 4.5s -> 1 long pause (not multiple)
  for (let t = 6000; t < 10500; t += 100) tracker.pushRms(0.002, t);
  assert.equal(tracker.getStats().longPauses, 1);

  // Resume speaking, then brief 1.5s pause -> still 1 long pause
  for (let t = 10500; t < 12000; t += 100) tracker.pushRms(0.07, t);
  for (let t = 12000; t < 13500; t += 100) tracker.pushRms(0.002, t);
  assert.equal(tracker.getStats().longPauses, 1);

  // Resume speaking, then another 3.2s silence -> 2 long pauses
  for (let t = 13500; t < 14500; t += 100) tracker.pushRms(0.07, t);
  for (let t = 14500; t <= 17800; t += 100) tracker.pushRms(0.001, t);
  assert.equal(tracker.getStats().longPauses, 2);
});

test('Bug 4c: SpeechRecognition auto-restarts when browser stops it unexpectedly, until user clicks stop', async () => {
  const instances = [];
  const transcripts = [];

  class FakeRecognition {
    constructor() {
      this.started = false;
      this.stopped = false;
      instances.push(this);
    }
    start() {
      this.started = true;
    }
    stop() {
      this.stopped = true;
      this.onend?.();
    }
    simulateBrowserDrop() {
      this.onend?.();
    }
  }

  const ctrl = new ResilientSpeechController({
    createRecognition: () => new FakeRecognition(),
    onTranscript: (t, isFinal) => transcripts.push({ t, isFinal }),
    restartDelayMs: 20,
  });

  ctrl.start('hi-IN');
  assert.equal(instances.length, 1);
  assert.equal(instances[0].started, true);
  assert.equal(instances[0].lang, 'hi-IN');

  // Browser unexpectedly ends recognition
  instances[0].simulateBrowserDrop();
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(instances.length, 2, 'Should have auto-restarted a new recognition instance');
  assert.equal(ctrl.restartCount, 1);

  // Now user explicitly stops -> must NOT restart
  ctrl.stop();
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(instances.length, 2, 'Must stay stopped after explicit user stop()');
});

test('Bug 3: SectionDraftStore saves per section, clears on switch to empty section, and clears on submit', () => {
  const backing = new Map();
  const fakeStorage = {
    getItem: (k) => (backing.has(k) ? backing.get(k) : null),
    setItem: (k, v) => backing.set(k, v),
  };
  const store = new SectionDraftStore(fakeStorage);

  store.save('proj1', 'Problem', 'Users waste 3 hours preparing demos.');
  assert.equal(store.load('proj1', 'Demo'), ''); // Switching to Demo gives clean empty box!
  store.save('proj1', 'Demo', 'Here is the live dashboard.');
  assert.equal(store.load('proj1', 'Problem'), 'Users waste 3 hours preparing demos.');
  store.clear('proj1', 'Problem');
  assert.equal(store.load('proj1', 'Problem'), '');
  assert.equal(store.load('proj1', 'Demo'), 'Here is the live dashboard.');
});

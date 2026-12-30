import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import {
  LookingAwayTracker,
  analyzeDeliveryText,
  buildPrivateDeliveryNotes,
  estimateHeadPoseFromLandmarks,
} from '../static/js/coaching.js';

test('Phase 6a: Stuttering is NEVER scored as restarts or fillers', () => {
  const stuttered = 'I-I-I built th-the FastAPI service we we deployed to to production.';
  const stats = analyzeDeliveryText(stuttered);
  assert.equal(stats.restartCount, 0, 'Stuttering must never be counted as restarts');
  assert.equal(stats.fillerCount, 0, 'Stuttering must never be counted as fillers');
  assert.ok(stats.wordCount >= 7);
});

test('Phase 6b: Detects multilingual fillers (EN/HI/MR) and deliberate restarts accurately', () => {
  const text = 'Um basically our API works, sorry let me rephrase, मतलब FastAPI वापरून म्हणजे fast आहे.';
  const stats = analyzeDeliveryText(text);
  assert.ok(stats.fillerCount >= 4, `Expected >=4 fillers, got ${stats.fillerCount}`);
  assert.equal(stats.restartCount, 1);
});

test('Phase 6c: MediaPipe geometric head-pose & LookingAwayTracker count episodes without emotion detection', () => {
  // Build synthetic 468-landmark face looking straight ahead
  const makeFace = (noseX, noseY) => {
    const arr = Array.from({ length: 468 }, () => ({ x: 0.5, y: 0.5, z: 0 }));
    arr[234] = { x: 0.3, y: 0.5, z: 0 }; // left cheek
    arr[454] = { x: 0.7, y: 0.5, z: 0 }; // right cheek
    arr[10] = { x: 0.5, y: 0.25, z: 0 }; // forehead
    arr[152] = { x: 0.5, y: 0.75, z: 0 }; // chin
    arr[1] = { x: noseX, y: noseY, z: 0 }; // nose tip
    return arr;
  };

  const centerPose = estimateHeadPoseFromLandmarks(makeFace(0.5, 0.5));
  assert.equal(centerPose.yawDeg, 0);
  assert.equal(centerPose.pitchDeg, 0);

  const turnedPose = estimateHeadPoseFromLandmarks(makeFace(0.68, 0.5));
  assert.ok(Math.abs(turnedPose.yawDeg) > 30);

  const tracker = new LookingAwayTracker({ yawThresholdDeg: 28, pitchThresholdDeg: 22, episodeMs: 2500 });
  // Looking at camera for 3s -> 0 episodes
  for (let t = 0; t <= 3000; t += 250) tracker.pushPose(centerPose, t);
  assert.equal(tracker.getStats().lookingAwayCount, 0);

  // Brief glance away (1s) -> 0 episodes
  for (let t = 3250; t <= 4250; t += 250) tracker.pushPose(turnedPose, t);
  tracker.pushPose(centerPose, 4500);
  assert.equal(tracker.getStats().lookingAwayCount, 0);

  // Sustained looking away for 3.25s -> 1 episode
  for (let t = 4750; t <= 8000; t += 250) tracker.pushPose(turnedPose, t);
  assert.equal(tracker.getStats().lookingAwayCount, 1);

  // Verify coaching.js explicitly disables MediaPipe blendshapes (zero emotion detection)
  const src = fs.readFileSync(new URL('../static/js/coaching.js', import.meta.url), 'utf8');
  assert.ok(src.includes('outputFaceBlendshapes: false'));
});

test('Phase 6d: Private delivery notes stay client-side with policy note', () => {
  const notes = buildPrivateDeliveryNotes({
    audioStats: { longPauses: 1, speakingSeconds: 30 },
    textStats: { fillerCount: 2, fillersFound: ['um', 'matlab'], restartCount: 1 },
    gazeStats: { lookingAwayCount: 1, lookingAwaySeconds: 3.0, eyeContactPercent: 88 },
    spokenWords: 65,
  });
  assert.equal(notes.privateOnly, true);
  assert.equal(notes.wpm, 130);
  assert.ok(notes.policyNote.includes('No emotion detection'));
  assert.ok(notes.policyNote.includes('No stutter scoring'));
});

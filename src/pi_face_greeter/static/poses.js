"use strict";

/** Scripted face poses by seconds since the state began. All motion is smooth: no flashing. */

const lerp = (a, b, k) => a + (b - a) * k;
const clamp01 = (k) => Math.min(1, Math.max(0, k));
const ease = (k) => clamp01(k) ** 2 * (3 - 2 * clamp01(k));
const EYES_HIDDEN = -5;

/** Woozy circles, then the eyes roll up out of sight while she wobbles. */
function glitchingPose(t) {
  const roll = ease((t - 1.4) / 1.2);
  const wobble = ease((t - 0.8) / 1.5);
  return {
    lid: 0.12 + 0.12 * Math.sin(t * 5) * wobble,
    mouth: wobble * (0.35 + 0.15 * Math.sin(t * 7)),
    x: Math.cos(t * 5) * (1 - roll),
    y: lerp(Math.sin(t * 5), EYES_HIDDEN, roll),
    shiftX: Math.sin(t * 13) * 7 * wobble,
    shiftY: Math.sin(t * 9) * 4 * wobble,
    tilt: Math.sin(t * 6) * 3 * wobble,
  };
}

/** Shakes her head clear with eyes squeezed shut, then blinks twice. */
function shakingPose(t) {
  const strength = ease(t / 0.3) * (1 - ease((t - 1.2) / 1));
  const swing = Math.sin(t * 13);
  const blinks = Math.max(0, 1 - Math.abs(t - 2.5) / 0.12) + Math.max(0, 1 - Math.abs(t - 2.9) / 0.12);
  return {
    lid: clamp01(1 - ease((t - 1.5) / 0.6) + blinks),
    mouth: 0.15 * strength,
    x: 0,
    y: 0,
    shiftX: swing * 60 * strength,
    shiftY: 0,
    tilt: swing * 7 * strength,
  };
}

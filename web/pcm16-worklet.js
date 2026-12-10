// Live captions (app.js liveCaptions): the microphone as 16 kHz mono PCM16, posted in ~100 ms frames.
// Runs in the AudioWorklet thread; `sampleRate` is the AudioContext's rate (often 44.1 or 48 kHz).
"use strict";

const TARGET = 16000;
const FRAME = 1600; // 100 ms at 16 kHz

class Pcm16 extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / TARGET;
    this.pos = 0; // position of the next output sample, in input samples (carried across blocks)
    this.out = new Int16Array(FRAME);
    this.n = 0;
  }

  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    // Each output sample averages the input samples it covers: a cheap low-pass, enough for speech.
    while (this.pos < ch.length) {
      const start = Math.floor(this.pos);
      const end = Math.min(ch.length, Math.max(start + 1, Math.floor(this.pos + this.step)));
      let sum = 0;
      for (let i = start; i < end; i++) sum += ch[i];
      const v = Math.max(-1, Math.min(1, sum / (end - start)));
      this.out[this.n++] = v < 0 ? v * 0x8000 : v * 0x7fff;
      if (this.n === FRAME) {
        this.port.postMessage(this.out.buffer, [this.out.buffer]);
        this.out = new Int16Array(FRAME);
        this.n = 0;
      }
      this.pos += this.step;
    }
    this.pos -= ch.length;
    return true;
  }
}

registerProcessor("pcm16", Pcm16);

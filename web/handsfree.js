// 👂 Hands-free: the microphone stays on. Silero VAD (in this page, @ricky0123/vad-web on onnxruntime-web, from
// web/vendor/vad) hears when you start and stop talking and hands each question to the app page, which transcribes
// it (Whisper), sends it and reads the answer aloud. The page pauses listening while it answers, so it doesn't hear
// itself. With the wake word on, only a question that starts with "Hey Jarvis" is sent: the audio is streamed to
// /api/wake (kit/wake.py, openWakeWord on this machine). Nothing leaves the machine.
"use strict";

const KitHandsFree = (() => {
  const BASE = "vendor/vad/";
  const ARMED_MS = 8000; // after "Hey Jarvis": the next question within 8 s is sent
  let loading = null;

  function script(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = resolve;
      s.onerror = () => reject(new Error(`could not load ${src}`));
      document.head.append(s);
    });
  }

  async function available() {
    try { return (await fetch(`${BASE}silero_vad_v5.onnx`, { method: "HEAD" })).ok; } catch { return false; }
  }

  function load() {
    loading ||= script(`${BASE}ort.wasm.min.js`).then(() => script(`${BASE}bundle.min.js`));
    return loading;
  }

  // "Hey Jarvis, what is ..." -> "what is ..." (Whisper writes the phrase many ways).
  function stripWake(text) {
    return String(text || "").replace(/^\W*(hey|hi|hay|a|okay|ok)?[\s,]*(jarvis|jarvas|travis|service)\b[\s,.!?:;-]*/i, "").trim();
  }

  function wakeSocket(onWake, onStatus) {
    const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/wake`;
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    let pending = [];
    let size = 0;
    ws.onmessage = (e) => {
      let m;
      try { m = JSON.parse(e.data); } catch { return; }
      if (m.type === "wake") onWake(m);
      else if (m.type === "error") onStatus(`Wake word unavailable: ${m.message}`);
    };
    return {
      ws,
      // 512-sample float frames from the VAD -> 16-bit PCM, sent about every 128 ms.
      send(frame) {
        if (ws.readyState !== WebSocket.OPEN) return;
        const pcm = new Int16Array(frame.length);
        for (let i = 0; i < frame.length; i++) pcm[i] = Math.max(-1, Math.min(1, frame[i])) * 0x7fff;
        pending.push(pcm);
        size += pcm.length;
        if (size < 2048) return;
        const all = new Int16Array(size);
        let at = 0;
        for (const p of pending) { all.set(p, at); at += p.length; }
        ws.send(all.buffer);
        pending = [];
        size = 0;
      },
      close() { ws.close(); },
    };
  }

  // onQuestion(audio: Float32Array at 16 kHz) is awaited; listening resumes when it settles.
  async function start({ wake = false, onQuestion, onStatus }) {
    await load();
    let armedUntil = 0;
    let socket = null;
    let busy = false;
    let stopped = false;
    const idle = () => onStatus(socket
      ? "👂 Hands-free: say “Hey Jarvis”, then your question"
      : "👂 Hands-free: just ask. It sends when you stop talking");
    if (wake) {
      socket = wakeSocket(() => {
        armedUntil = Date.now() + ARMED_MS;
        onStatus("👂 Yes? Ask your question…");
      }, onStatus);
    }
    const vad = await window.vad.MicVAD.new({
      model: "v5",
      baseAssetPath: BASE,
      onnxWASMBasePath: new URL(BASE, location.href).href, // imported as a module: must be a full URL
      ortConfig: (ort) => { ort.env.logLevel = "error"; ort.env.wasm.numThreads = 1; },
      redemptionMs: 900, // this long a pause ends the question
      minSpeechMs: 300,
      onSpeechStart: () => { if (!busy) onStatus("👂 Hearing you…"); },
      onVADMisfire: () => { if (!busy) idle(); },
      onFrameProcessed: (_probs, frame) => { if (socket && !busy) socket.send(frame); },
      onSpeechEnd: async (audio) => {
        if (busy) return;
        // The phrase is said at the start of the question, so its "wake" arrives before the question ends.
        if (socket && Date.now() > armedUntil) { idle(); return; }
        busy = true;
        armedUntil = 0;
        await vad.pause();
        try {
          const again = await onQuestion(audio, { wake: Boolean(socket) });
          if (again === "rearm") armedUntil = Date.now() + ARMED_MS; // only "Hey Jarvis" was said
        } finally {
          busy = false;
          if (!stopped) { await vad.start(); if (!armedUntil) idle(); }
        }
      },
    });
    idle();
    return {
      wake: Boolean(socket),
      async stop() {
        stopped = true;
        if (socket) socket.close();
        await vad.destroy();
      },
    };
  }

  return { available, start, stripWake };
})();

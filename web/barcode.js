// 🔳 QR codes and barcodes in a photo, read in the browser on this machine: zxing-wasm's reader build in
// web/vendor/barcode/ (SHA-256 pinned by scripts/fetch_vendor.py barcode). Loaded the first time a photo is added.
// zxing-wasm looks for its .wasm on a CDN by default; locateFile below points it at the kit's own copy instead.
// Codes are shown under the photo and added to the question for the model. Links are shown as text, never opened;
// Wi-Fi codes are shown as network + password.
(function () {
  const DIR = "vendor/barcode/";
  const MISSING = "the barcode reader is not installed: run python scripts/fetch_vendor.py barcode";
  let ready = null;

  function load() {
    ready ||= new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = `${DIR}zxing-reader.js`;
      s.onload = () => {
        const z = window.ZXingWASM;
        z.prepareZXingModule({ overrides: { locateFile: (path) => DIR + path }, fireImmediately: true })
          .then(() => resolve(z), reject);
      };
      s.onerror = () => reject(new Error(MISSING));
      document.head.append(s);
    }).catch((e) => { ready = null; throw e; });
    return ready;
  }

  // WIFI:T:WPA;S:Home net;P:pa\;ss;H:false;;  ->  {network, password, security, hidden}
  function wifi(text) {
    if (!/^WIFI:/i.test(text)) return null;
    const fields = {};
    for (const m of text.slice(5).matchAll(/([A-Z]):((?:\\.|[^;])*);/gi)) {
      fields[m[1].toUpperCase()] = m[2].replace(/\\(.)/g, "$1");
    }
    if (!fields.S) return null;
    return { network: fields.S, password: fields.P || "", security: fields.T || "open", hidden: /^true$/i.test(fields.H || "") };
  }

  const NAMES = { QRCode: "QR code", MicroQRCode: "Micro QR", EAN13: "EAN-13 barcode", EAN8: "EAN-8 barcode",
    UPCA: "UPC-A barcode", UPCE: "UPC-E barcode", Code128: "Code 128 barcode", Code39: "Code 39 barcode",
    DataMatrix: "Data Matrix", PDF417: "PDF417", Aztec: "Aztec code", ITF: "ITF barcode" };

  // One found code -> {kind, text, line}: `line` is how the page and the model see it.
  function describe(r) {
    const kind = NAMES[r.format] || `${r.format} code`;
    const w = wifi(r.text);
    if (w) return { kind, text: r.text, wifi: w,
      line: `${kind}: Wi-Fi network "${w.network}", password "${w.password}" (${w.security}${w.hidden ? ", hidden" : ""})` };
    if (/^https?:\/\//i.test(r.text)) return { kind, text: r.text, line: `${kind}: link ${r.text} (not opened)` };
    return { kind, text: r.text, line: `${kind}: ${r.text}` };
  }

  // A File/Blob of the photo (the original, before downscaling: small barcodes need the pixels) -> found codes.
  async function scan(blob) {
    const z = await load();
    const found = await z.readBarcodes(blob, { tryHarder: true, maxNumberOfSymbols: 8 });
    const seen = new Set();
    return found.filter((r) => r.isValid && r.text && !seen.has(r.format + r.text) && seen.add(r.format + r.text))
      .map(describe);
  }

  // For the model: appended to the question, so a receipt app also gets the product code or the payment QR.
  function asText(codes) {
    return codes.length
      ? `Codes found in the photo (read exactly on this machine):\n${codes.map((c) => `- ${c.line}`).join("\n")}`
      : "";
  }

  // Under the photo: one chip per code; the text is selectable, links are not links.
  function view(codes) {
    const wrap = document.createElement("div");
    wrap.className = "chips codes";
    for (const c of codes) {
      const chip = document.createElement("span");
      chip.className = "chip code";
      chip.title = c.text;
      chip.textContent = `🔳 ${c.line}`;
      wrap.append(chip);
    }
    return wrap;
  }

  window.KitBarcode = { scan, asText, view, wifi, describe, MISSING };
})();

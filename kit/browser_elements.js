// kit/browser.py runs this in the open page: it numbers the visible links, buttons and fields (data-kit-n) and
// returns them, so the model can say click(3) or type_text(2, ...). Page content never runs in the kit.
(max) => {
  document.querySelectorAll('[data-kit-n]').forEach((e) => e.removeAttribute('data-kit-n'));
  const sel = 'a[href], button, input:not([type=hidden]), textarea, select, [role=button], [role=link], summary';
  const out = [];
  for (const e of document.querySelectorAll(sel)) {
    const r = e.getBoundingClientRect();
    const st = getComputedStyle(e);
    if (r.width < 2 || r.height < 2 || st.visibility === 'hidden' || st.display === 'none') continue;
    const tag = e.tagName.toLowerCase();
    const kind = tag === 'a' || e.getAttribute('role') === 'link' ? 'link'
      : tag === 'input' || tag === 'textarea' ? `field (${e.type || 'text'})` : tag === 'select' ? 'choice' : 'button';
    const label = (e.innerText || e.value || e.getAttribute('aria-label') || e.getAttribute('placeholder')
      || e.getAttribute('title') || e.getAttribute('name') || '').replace(/\s+/g, ' ').trim().slice(0, 80);
    if (!label && kind === 'link') continue;
    out.push({ n: out.length + 1, kind, label, href: tag === 'a' ? e.href : '' });
    e.setAttribute('data-kit-n', String(out.length));
    if (out.length >= max) break;
  }
  return out;
}

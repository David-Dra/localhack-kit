"""python -m kit.smoke [--profile P]: prove this machine can run the kit. Exits 1 on any FAIL.

Lemonade downloads a missing model on first use, which would need internet at the venue, so calls are only made
for models that are already on disk; a missing model is a FAIL with the `lemonade pull` fix.
"""

from __future__ import annotations

import argparse
import sys

from kit import llm, offline, router
from kit.config import ROLES, load_config

OPTIONAL = {
    "rerank": "document search then uses embedding order alone",
    "edit": "pictures then have no ✏️ Edit button and no edit_image tool",
}
# Optional roles whose model may be set but not pulled yet (a big download): INFO, not FAIL.
INFO_WHEN_MISSING = ("edit",)


class Smoke:
    def __init__(self) -> None:
        self.failed = 0

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        if not ok:
            self.failed += 1
        print(f"{'PASS' if ok else 'FAIL'} {name}{f'  ({detail})' if detail else ''}", flush=True)
        return ok


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m kit.smoke")
    p.add_argument("--profile")
    args = p.parse_args(argv)
    cfg = load_config(profile=args.profile)
    # Every check below runs behind the offline guard, so a PASS means it works with no internet at all.
    guarded = offline.wanted()
    if guarded:
        offline.install(cfg.lemonade_url)
    try:
        return _checks(cfg, guarded)
    finally:
        if guarded:
            offline.uninstall()


def _checks(cfg, guarded: bool) -> int:
    s = Smoke()
    print(f"profile={cfg.profile} lemonade={cfg.lemonade_url}")
    if guarded:
        s.check("offline guard", offline.probe(), "a connection to a public address was refused in-process")
    else:
        print("INFO offline guard  off (LOCALHACK_OFFLINE=0)")

    try:
        have = set(llm.downloaded_models(cfg))
        s.check("lemonade reachable", True, cfg.lemonade_url)
    except llm.LemonadeError as e:
        s.check("lemonade reachable", False, str(e))
        print("FAIL: 1+ checks failed")
        return 1

    present = {}
    for role in ROLES:
        model = cfg.models.get(role, "")
        if not model and role in OPTIONAL:
            print(f"INFO model {role}  not set (optional: {OPTIONAL[role]})")
            present[role] = False
        elif not model:
            present[role] = s.check(f"model {role}", False, f"no model set in profiles/{cfg.profile}.yaml")
        elif role in INFO_WHEN_MISSING and model not in have:
            print(f"INFO model {role}  {model} not downloaded (optional: {OPTIONAL[role]}; the setup script pulls it)")
            present[role] = False
        else:
            present[role] = s.check(
                f"model {role}",
                model in have,
                model if model in have else f"{model} not downloaded. Run: lemonade pull {model}",
            )

    if present["chat"]:
        try:
            r = llm.chat(cfg, [{"role": "user", "content": "Reply with the single word: ok"}], max_tokens=10)
            where = f" on {r.device} ({r.backend})" if r.device else ""
            s.check("chat call", bool(r.text.strip()), f"{r.model}{where} {r.ms} ms: {r.text.strip()[:40]!r}")
        except llm.LemonadeError as e:
            s.check("chat call", False, str(e))
    else:
        s.check("chat call", False, "skipped: chat model not downloaded")

    if present["embed"]:
        try:
            vecs = llm.embed(cfg, ["hello", "world"])
            s.check("embedding call", len(vecs) == 2 and len(vecs[0]) > 0, f"{cfg.models['embed']} dim={len(vecs[0])}")
        except llm.LemonadeError as e:
            s.check("embedding call", False, str(e))
    else:
        s.check("embedding call", False, "skipped: embed model not downloaded")

    if present["rerank"]:
        try:
            scores = llm.rerank(cfg, "what colour are apples", ["Cars have wheels.", "Apples are red or green."])
            s.check("rerank call", scores[1] > scores[0], f"{cfg.models['rerank']} put the apple sentence first")
        except llm.LemonadeError as e:
            s.check("rerank call", False, str(e))

    _router(cfg, s)
    _vendor()
    print(f"INFO hardware  {hardware_line(llm.hardware(cfg))}")
    print("all PASS" if not s.failed else f"FAIL: {s.failed} check(s) failed")
    return 1 if s.failed else 0


def _vendor() -> None:
    """Files the setup scripts fetch for the page (scripts/fetch_vendor.py). Optional: INFO only, never a FAIL."""
    import importlib.util

    from kit.config import ROOT

    spec = importlib.util.spec_from_file_location("fetch_vendor", ROOT / "scripts" / "fetch_vendor.py")
    fv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fv)
    for name, (_, missing) in fv.BUNDLES.items():
        gone = missing()
        state = f"missing {', '.join(gone)}; fetch with: python scripts/fetch_vendor.py {name}" if gone else "ok"
        print(f"INFO setup files {name}  {state}")


def _router(cfg, s: Smoke) -> None:
    """Lemonade's router is optional: INFO until it is registered, then one routed call must work."""
    st = router.status(cfg)
    if not st["configured"]:
        return
    if st.get("error") or not st["current"]:
        why = st.get("error") or ("out of date" if st["registered"] else "not registered")
        print(f"INFO router  {why}; register it with: python -m kit.router (downloads nothing)")
        return
    try:
        r = llm.chat(
            cfg, [{"role": "user", "content": "Reply with the single word: ok"}], model=router.NAME, max_tokens=10
        )
        rule = r.route["rule"] if r.route else "?"
        s.check("router call", bool(r.route and r.text.strip()), f"{router.NAME}: rule {rule} -> {r.model} {r.ms} ms")
    except llm.LemonadeError as e:
        s.check("router call", False, str(e))


def hardware_line(hw: dict) -> str:
    """'Apple M4 · GPU (Apple M4) · CPU · NPU: not supported on macOS'. Informational: no NPU is not a failure."""
    if not hw.get("lemonade"):
        return "Lemonade did not describe the hardware (GET /system-info)"
    parts = [hw.get("processor") or "unknown processor"]
    for d in hw["devices"]:
        parts.append(f"{d['label']} ({d['name']})" if d["available"] else f"{d['label']}: {d['note']}")
    return " · ".join(parts)


if __name__ == "__main__":
    sys.exit(main())

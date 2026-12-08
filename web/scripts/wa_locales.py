#!/usr/bin/env python3
"""Sync the web-automation copy into ``locales/{en,zh}/app.json``.

The automation surfaces write their strings inline as
``tt("wa.key", "English", "中文")`` so the Chinese sits next to the English
it translates. This script extracts every literal triple and merges it into
the flat locale files (existing keys keep their position, new ones are
appended, unrelated keys are untouched), so the
i18n parity check keeps passing and runtime lookups find the Chinese.

Usage (from ``web/``)::

    python3 scripts/wa_locales.py           # write
    python3 scripts/wa_locales.py --check   # exit 1 if locales are stale
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
SOURCES = [
    WEB / "components" / "webauto",
    WEB / "components" / "apiauto",
    WEB / "components" / "appauto",
    WEB / "features" / "settings" / "sections" / "AutomationSettingsSection.tsx",
]
LOCALES = {lang: WEB / "locales" / lang / "app.json" for lang in ("en", "zh")}

# A JS string literal in double or single quotes (escapes allowed).
_STR = r'''("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')'''
_CALL = re.compile(r"\btt\(\s*" + _STR + r"\s*,\s*" + _STR + r"\s*,\s*" + _STR, re.S)


def _unquote(literal: str) -> str:
    body = literal[1:-1]
    if literal[0] == "'":
        body = body.replace("\\'", "'").replace('"', '\\"')
    return json.loads(f'"{body}"')


def extract() -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    files: list[Path] = []
    for src in SOURCES:
        files.extend(sorted(src.rglob("*.tsx")) + sorted(src.rglob("*.ts")) if src.is_dir() else [src])
    conflicts = []
    for path in files:
        for match in _CALL.finditer(path.read_text(encoding="utf-8")):
            key, en, zh = (_unquote(g) for g in match.groups())
            if key in found and found[key] != (en, zh):
                conflicts.append(f"{path.relative_to(WEB)}: {key!r} {found[key]} != {(en, zh)}")
                continue
            found[key] = (en, zh)
    if conflicts:
        sys.exit("conflicting copy for the same key:\n  " + "\n  ".join(conflicts))
    return found


def main() -> int:
    check = "--check" in sys.argv
    triples = extract()
    stale = False
    for idx, (lang, path) in enumerate(LOCALES.items()):
        data = json.loads(path.read_text(encoding="utf-8"))
        merged = dict(data)
        for key, pair in triples.items():
            merged[key] = pair[idx]
        if merged != data:
            stale = True
            if not check:
                path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(triples)} automation keys {'checked' if check else 'synced'}")
    if check and stale:
        print("locales are stale: run python3 scripts/wa_locales.py", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Validate i18n language packs and zero-internet permission constraints for bb10-call-recorder."""
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER_RE = re.compile(r"\{(\d+)\}")

PACK_SETS = [
    ("mobile", ROOT / "mobile" / "native" / "assets" / "i18n"),
    ("desktop", ROOT / "i18n" / "desktop"),
]


def check_pack_set(name, pack_dir):
    errors = []
    en_path = pack_dir / "en.json"
    if not en_path.is_file():
        return [f"[{name}] Missing canonical en.json: {en_path}"], 0
    en = json.loads(en_path.read_text(encoding="utf-8"))
    en_strings = en.get("strings") or {}
    packs = sorted(pack_dir.glob("*.json"))
    for p in packs:
        data = json.loads(p.read_text(encoding="utf-8"))
        meta = data.get("_meta") or {}
        for req in ("code", "name", "native_name", "direction"):
            if not str(meta.get(req) or "").strip():
                errors.append(f"[{name}:{p.name}] _meta.{req} missing")
        strings = data.get("strings") or {}
        if p.name == "zh.json":
            missing = set(en_strings.keys()) - set(strings.keys())
            extra = set(strings.keys()) - set(en_strings.keys())
            if missing:
                errors.append(f"[{name}:zh.json] missing keys: {sorted(missing)}")
            if extra:
                errors.append(f"[{name}:zh.json] extra keys: {sorted(extra)}")
        for k, v in strings.items():
            if not isinstance(v, str) or not v.strip():
                errors.append(f"[{name}:{p.name}] empty string for key {k}")
                continue
            if k in en_strings:
                want = sorted(PLACEHOLDER_RE.findall(en_strings[k]))
                got = sorted(PLACEHOLDER_RE.findall(v))
                if want != got:
                    errors.append(f"[{name}:{p.name}] placeholder mismatch on {k}: {got} != {want}")
    return errors, len(packs)


def check_security_and_cpp():
    errors = []
    bar_xml = (ROOT / "mobile" / "native" / "bar-descriptor.xml").read_text(encoding="utf-8")
    tree = ET.fromstring(bar_xml)
    perms = [el.text.strip() for el in tree.findall(".//{http://www.qnx.com/schemas/application/1.0}permission") if el.text]
    if "access_internet" in perms:
        errors.append("bar-descriptor.xml must never request access_internet")
    for src in (ROOT / "mobile" / "native" / "src").glob("*"):
        if src.is_file() and src.suffix in (".h", ".cpp"):
            text = src.read_text(encoding="utf-8", errors="replace")
            if "QJsonDocument" in text:
                errors.append(f"{src.name} uses QJsonDocument (not available in Qt 4.8)")
            if "QtNetwork" in text:
                errors.append(f"{src.name} uses QtNetwork (violates offline guarantee)")
    return errors


def main():
    errors = []
    counts = []
    for name, pack_dir in PACK_SETS:
        errs, count = check_pack_set(name, pack_dir)
        errors.extend(errs)
        counts.append(f"{name}={count}")
    errors.extend(check_security_and_cpp())
    if errors:
        for e in errors:
            print("ERROR:", e, file=sys.stderr)
        return 1
    print(f"OK: bb10-call-recorder i18n validated ({', '.join(counts)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

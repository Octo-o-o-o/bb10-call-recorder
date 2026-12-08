# Translating BB10 Call Recorder

Both the BlackBerry 10 Cascades app and the Windows desktop helper auto-discover JSON language packs at runtime with zero code changes. English (`en.json`) is the canonical source and fallback for any missing key.

## Directories

- **Mobile Cascades UI**: `mobile/native/assets/i18n/<lang>.json`
- **Desktop GUI**: `i18n/desktop/<lang>.json`

## Adding Vietnamese (`vi.json`)

1. Copy `en.json` to `vi.json` in both directories.
2. Update `_meta`:
   ```json
   "_meta": {
     "code": "vi",
     "name": "Vietnamese",
     "native_name": "Tiếng Việt",
     "direction": "ltr"
   }
   ```
3. Translate strings under `"strings"`, preserving `{0}`, `{1}` placeholders and keeping ActionBar / button labels short enough for 720×720 screens.
4. Validate:
   ```bash
   python tools/check_i18n.py
   python -m unittest discover -s tests -v
   ```

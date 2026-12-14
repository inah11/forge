#!/usr/bin/env bash
# One-time setup on a new machine/account. Idempotent.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
chmod +x "$HERE/bin/forge" "$HERE/bin/guard.py"

command -v claude >/dev/null || { echo "install Claude Code first: npm i -g @anthropic-ai/claude-code && claude login"; exit 1; }
command -v python3 >/dev/null || { echo "python3 required"; exit 1; }

SRT_PKG="@anthropic-ai/sandbox-runtime@0.0.83"   # must match SRT_VERSION in bin/forge
if ! command -v srt >/dev/null; then
  echo "forge runs agents and tests sandboxed, which needs srt ($SRT_PKG)."
  read -rp "Install it now with npm install -g? [y/N] " ANSWER || ANSWER=n   # nobody to answer (a script, CI): no
  if [ "$ANSWER" = y ] || [ "$ANSWER" = Y ]; then
    npm install -g "$SRT_PKG" || echo "Could not install srt (see npm's message above); setup continues."
  fi
  command -v srt >/dev/null || echo "srt is not installed. forge will not run tests until it is (npm install -g $SRT_PKG), unless forge.json sets \"isolation\": \"off\"."
fi

if [ ! -f "$HERE/forge.json" ]; then
  cp "$HERE/forge.example.json" "$HERE/forge.json"
  echo "Created $HERE/forge.json from the example."
  echo "Edit $HERE/forge.json (repos and their test_cmd, tracker, identity, sandbox domains), then run ./install.sh again."
  exit 0
fi

if grep -q '/ABSOLUTE/PATH/TO/REPO' "$HERE/forge.json"; then
  read -rp "Absolute path to the repo forge should work on: " REPO
  python3 - "$HERE/forge.json" "$REPO" <<'PY'
import json,sys
p,repo=sys.argv[1],sys.argv[2]
c=json.load(open(p)); c["repo"]=repo; json.dump(c,open(p,"w"),indent=2)
PY
fi

"$HERE/bin/forge" init
echo
echo "Add to your shell profile:   export PATH=\"$HERE/bin:\$PATH\""
echo "Then:  forge login && forge doctor && forge next <issue>"

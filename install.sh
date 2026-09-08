#!/usr/bin/env bash
# Install agentmeter as a real command you can run from anywhere.
#
# Homebrew's Python refuses `pip install --user` (PEP 668), so this creates a
# private virtualenv for the tool and links its entry point onto your PATH.
# That is the same thing pipx does, without needing pipx.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$HERE/.venv"

say() { printf '  %s\n' "$*"; }

echo
echo "Installing agentmeter"
echo "====================="

# 1. private virtualenv
if [ ! -x "$VENV/bin/python" ]; then
  say "creating virtualenv at .venv"
  python3 -m venv "$VENV"
else
  say "reusing existing virtualenv"
fi

# 2. the package itself
say "installing the package"
"$VENV/bin/python" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true
"$VENV/bin/python" -m pip install --quiet -e "$HERE"

# 3. put it on PATH
TARGET=""
for dir in "$HOME/.local/bin" /opt/homebrew/bin /usr/local/bin; do
  if [ -d "$dir" ] && [ -w "$dir" ] && printf '%s' ":$PATH:" | grep -q ":$dir:"; then
    TARGET="$dir"
    break
  fi
done

if [ -z "$TARGET" ]; then
  mkdir -p "$HOME/.local/bin"
  TARGET="$HOME/.local/bin"
  say "linked into $TARGET, which is NOT on your PATH yet."
  say "Add this line to ~/.zshrc, then open a new terminal:"
  echo
  echo "    export PATH=\"\$HOME/.local/bin:\$PATH\""
  echo
fi

ln -sf "$VENV/bin/agentmeter" "$TARGET/agentmeter"
say "linked $TARGET/agentmeter"

echo
if command -v agentmeter >/dev/null 2>&1; then
  echo "  Done. Installed version: $(agentmeter --version)"
  echo
  echo "  Try it:"
  echo "      agentmeter tools     # what it can read"
  echo "      agentmeter doctor    # everything at once"
else
  echo "  Installed, but 'agentmeter' is not on your PATH yet."
  echo "  Open a new terminal, or run it directly:"
  echo "      $TARGET/agentmeter doctor"
fi
echo

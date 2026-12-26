#!/bin/bash
set -euo pipefail

# Exit 0: Claude Code drops all output of a chat command that fails.
if [ "${1:-}" = report ]; then
  shift
  "$0" "$@" 2>&1 || echo "deckmate: this failed with exit code $?."
  exit 0
fi

plugin_root=$(cd "$(dirname "$0")/.." && pwd)
stable="$HOME/.local/share/deckmate"
bin="$stable/.venv/bin"
usage="usage: plugin.sh setup claude|codex|clone | uninstall | start|stop dock|deck [--home] | status"

die() {
  echo "deckmate: $*" >&2
  exit 1
}

require() {
  [ "$(uname -s)" = Darwin ] || die "deckmate runs on macOS only."
  [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 26 ] || die "deckmate needs macOS 26 or later."
  command -v uv >/dev/null || die "uv not found. Install it: https://docs.astral.sh/uv/"
  command -v jq >/dev/null || die "jq not found. Install it: brew install jq"
  xcode-select -p >/dev/null 2>&1 ||
    die "Xcode command line tools not found. Install them: xcode-select --install"
}

own_copy() {
  [ ! -L "$stable" ] && [ ! -e "$stable/.git" ]
}

installed() {
  [ -x "$bin/deckmate" ] || die "deckmate is not set up yet. Run its setup command first."
}

setup() {
  require
  own_copy || die "$stable is a link or a git clone. Move it, or run its own deckmate-install."
  mkdir -p "$stable"
  # An allow-list, so .git and .venv stay out. Excludes come first: the first rule wins.
  local rules=(--exclude .build --exclude __pycache__) part
  for part in pyproject.toml uv.lock .python-version README.md LICENSE; do rules+=(--include "/$part"); done
  for part in src hooks shared dock scripts; do rules+=(--include "/$part/***"); done
  rules+=(--exclude /assets/icons --include /assets/ --include /assets/LICENSE)
  rules+=(--include '/assets/*/' --include '/assets/*/frames/***' --exclude '/assets/**')
  rsync -a --delete "${rules[@]}" --exclude '/*' "$plugin_root/" "$stable/"
  uv sync --frozen --no-dev --quiet --project "$stable"
  if [ "$1" = clone ]; then "$bin/deckmate-install"; else "$bin/deckmate-install" --plugin "$1"; fi
  echo "Installed from: $stable"
}

uninstall() {
  if [ -x "$bin/deckmate-uninstall" ]; then
    "$bin/deckmate-uninstall"
  elif ls "$HOME/Library/LaunchAgents"/com.strivn.deckmate*.plist >/dev/null 2>&1; then
    die "deckmate's copy in $stable is gone, but its LaunchAgents are not. Run setup, then uninstall."
  fi
  if [ ! -e "$stable" ] && [ ! -L "$stable" ]; then
    echo "Nothing to remove: there is no $stable"
  elif own_copy; then
    rm -rf "$stable"
    echo "Removed: $stable"
  else
    echo "Kept: $stable (a link or a git clone, so not made by deckmate)"
  fi
}

case "${1:-}" in
  setup)
    case "$#:${2:-}" in
      2:claude | 2:codex | 2:clone) setup "$2" ;;
      *) die "$usage" ;;
    esac
    ;;
  uninstall) uninstall ;;
  start | stop)
    installed
    exec "$bin/deckmate" "$@"
    ;;
  status)
    installed
    exec "$bin/deckmate" status
    ;;
  *) die "$usage" ;;
esac

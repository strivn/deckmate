#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
out_dir="$repo_root/assets/icons"
mkdir -p "$out_dir"

apps=(
  "music:/System/Applications/Music.app"
  "safari:/Applications/Safari.app"
  "finder:/System/Library/CoreServices/Finder.app"
  "terminal:/System/Applications/Utilities/Terminal.app"
  "claude:/Applications/Claude.app"
)

for entry in "${apps[@]}"; do
  name="${entry%%:*}"
  bundle="${entry#*:}"
  if [[ ! -d "$bundle" ]]; then
    echo "skip $name (not installed: $bundle)"
    continue
  fi

  icns_name="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIconFile' \
    "$bundle/Contents/Info.plist" 2>/dev/null || true)"
  if [[ -z "$icns_name" ]]; then
    echo "skip $name (no CFBundleIconFile in Info.plist)"
    continue
  fi
  [[ "$icns_name" != *.icns ]] && icns_name="${icns_name}.icns"
  icns="$bundle/Contents/Resources/$icns_name"
  if [[ ! -f "$icns" ]]; then
    echo "skip $name (no icns at $icns)"
    continue
  fi

  if sips -s format png -z 80 80 "$icns" --out "$out_dir/$name.png" >/dev/null 2>&1; then
    echo "ok   $name.png"
  else
    echo "skip $name (sips failed on $icns)"
  fi
done

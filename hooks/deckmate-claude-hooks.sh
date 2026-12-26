#!/bin/bash -p
# Every path exits 0: a failing hook would break the session.
set -uo pipefail

# The Mac's tools first; -p above keeps out the shell's functions and BASH_ENV.
export PATH=/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin

state="${1:-}"
if [ -z "$state" ]; then
  exit 0
fi
reason="${2:-}"
root="${DECK_STATE_DIR:-$HOME/Library/Application Support/strivn.deckmate/state}"
umask 077
{ [ -d "$root" ] && [ -O "$root" ] && [ ! -L "$root" ]; } || exit 0

make_folder() {
  # No -p: a root removed meanwhile stays removed.
  [ -d "$1" ] || mkdir "$1" 2>/dev/null || [ -d "$1" ]
}

has_open_request() {
  local file
  for file in "$root/sessions/$1.json" "$root/subagents/$1".*.json; do
    [ -f "$file" ] && [[ $(<"$file") == *'"reason":"permission"'* ]] && return 0
  done
  return 1
}

payload=""
if [ ! -t 0 ]; then
  payload="$(cat)"
fi

if [ "$state" = "resume" ]; then
  state="working"
  if [[ ${payload:0:2000} =~ \"session_id\":\ ?\"([A-Za-z0-9_-]+)\" ]]; then
    has_open_request "${BASH_REMATCH[1]}" || exit 0
  fi
fi

note() {
  printf '%s %s\n' "$(date -Iseconds 2>/dev/null || date)" "$1" >>"$root/hook-errors.log" 2>/dev/null || true
}

case "$reason" in
  "" | permission | done | error) ;;
  *)
    note "unknown reason '$reason' ignored"
    reason=""
    ;;
esac

sid=""
perm=""
ts=""
prompt=""
ask_json=""
kind=""
mode=""
event=""
agent=""
if command -v jq >/dev/null 2>&1; then
  # One jq per event; a field that can hold a newline is encoded, one field per line.
  read_fields() {
    printf '%s' "$payload" | jq -r --arg reason "$reason" '
      def short: sub("\\A\\s+"; "") | if length > 1000 then .[0:1000] + "…" else . end;
      def fold: short | gsub("\\s+"; " ") | sub("^ "; "") | sub(" $"; "");
      def text: if type == "string" then fold else "" end;
      def oneline: tostring | gsub("[\\r\\n]"; "");
      def ask:
        if .hook_event_name == "Notification" then .message | text
        elif .tool_name == "AskUserQuestion" then
          .tool_input | if type == "object" then .questions else null end
          | if type == "array" then .[0] else null end
          | if type == "object" then .question else null end | text
        elif .tool_name == "ExitPlanMode" then "Implement this plan?"
        else
          [(.tool_name | text),
           ((.tool_input | if type == "object" then [.command, .file_path, .url] else [] end)
            | map(text) | map(select(. != "")) | first // "")]
          | map(select(. != "")) | join(": ")
        end
        | if length > 120 then .[0:119] + "…" else . end
        | if . == "" then "" else @json end;
      [(.session_id // "" | oneline), (.permission_mode // "" | oneline), now,
       (.prompt // "" | @base64),
       (if $reason == "permission" then ask else "" end),
       (if $reason != "permission" then ""
        elif .tool_name == "AskUserQuestion" then "question" else "permission" end),
       (if $reason != "permission" then ""
        elif .permission_mode == "plan" then "planning" else "doing" end),
       (.hook_event_name // "" | oneline), (.agent_id // "" | oneline)] | join("\n")' \
      2>/dev/null
  }
  # jq refuses half an emoji, so replace each and read again.
  if ! fields="$(read_fields)"; then
    payload="$(printf '%s' "$payload" | PERL5OPT='' PERL5LIB='' perl -pe '
      s{(\\\\|\\u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2})|\\u[dD][89abAB][0-9a-fA-F]{2}}
       {$1 // "\\ufffd"}ge' 2>/dev/null)"
    fields="$(read_fields)" || note "could not read a hook payload (state '$state' lost)"
  fi
  if [ -n "$fields" ]; then
    { IFS= read -r sid; IFS= read -r perm; IFS= read -r ts; IFS= read -r prompt_b64
      IFS= read -r ask_json; IFS= read -r kind; IFS= read -r mode
      IFS= read -r event; IFS= read -r agent; } <<EOF
$fields
EOF
    if [ -n "$prompt_b64" ]; then
      prompt="$(printf '%s' "$prompt_b64" | base64 --decode 2>/dev/null || true)"
    fi
  fi
else
  note "jq not found on PATH; per-session board disabled (brew install jq)"
fi

if [ "$state" = "working" ] && [ "$perm" = "plan" ]; then
  state="planning"
fi

[[ $sid =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$ ]] || sid=""
[[ $agent =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$ ]] || agent=""

if [ "$state" = "said" ]; then
  [ -n "$sid" ] || exit 0
  make_folder "$root/said" || exit 0
  target="$root/said/$sid"
  tmp="$target.$$.tmp"
  if ! printf '%s' "$payload" | jq -j '
      (.tool_input.recap // "") | if type == "string" then . else "" end
      | sub("\\A\\s+"; "") | if length > 1000 then .[0:1000] + "…" else . end
      | gsub("\\s*[\\r\\n]\\s*"; " ") | sub("^\\s+"; "") | sub("\\s+$"; "")
      | ((capture("^(?<s>.*?[.?!])(?=\\s|$)") | .s) // .)
      | if length > 120 then .[0:119] + "…" else . end' >"$tmp" 2>/dev/null; then
    note "could not read the wrap_up recap for $sid (line unchanged)"
    rm -f "$tmp" 2>/dev/null || true
    exit 0
  fi
  if [ ! -s "$tmp" ]; then
    rm -f "$tmp" 2>/dev/null || true
    exit 0
  fi
  if ! mv "$tmp" "$target" 2>/dev/null; then
    note "could not write $target (line lost)"
    rm -f "$tmp" 2>/dev/null || true
  fi
  exit 0
fi

forget_subagents() {
  set -- "$root/subagents/$sid".*.json
  [ ! -e "$1" ] || rm -f "$@" 2>/dev/null || true
}

if [ -n "$sid" ]; then
  folder="$root/sessions"
  target="$folder/$sid.json"
  if [ -n "$agent" ]; then
    folder="$root/subagents"
    target="$folder/$sid.$agent.json"
  fi
  if [ "$state" = "leave" ] || { [ -n "$agent" ] && [ "$reason" = "done" ]; }; then
    { [ -n "$agent" ] && [ -e "$target" ]; } && rm -f "$target" 2>/dev/null
    exit 0
  fi
  if [ "$state" = "end" ]; then
    rm -f "$target" "$root/renamed/$sid" "$root/said/$sid" "$root/dismissed/$sid"
    forget_subagents
    exit 0
  fi
  make_folder "$folder" || exit 0
  # Hooks of one session run in parallel, so each needs its own temp name.
  tmp="$target.$$.tmp"
  extra=""
  if [ -n "$reason" ]; then
    extra=",\"reason\":\"$reason\""
    if [ "$event" = "Notification" ] && has_open_request "$sid"; then
      exit 0
    fi
    if [ "$reason" = "permission" ]; then
      extra="$extra,\"kind\":\"$kind\",\"mode\":\"$mode\""
    fi
    if [ "$reason" = "permission" ] && [ -n "$ask_json" ]; then
      extra="$extra,\"ask\":$ask_json"
    fi
  fi
  # No ranges: bash 3.2 matches A-Z by collation, which lets accented letters through.
  safe='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._:-'
  term="${TERM_PROGRAM:-}"
  if [ -n "$term" ]; then
    extra="$extra,\"terminal\":\"${term//[^$safe]/_}\""
  fi
  iterm_sid="${ITERM_SESSION_ID:-}"
  if [ -n "$iterm_sid" ]; then
    extra="$extra,\"iterm_session_id\":\"${iterm_sid//[^$safe]/_}\""
  fi
  app="${__CFBundleIdentifier:-}"
  if [ -n "$app" ] && [ -z "${app//[$safe]/}" ]; then
    extra="$extra,\"terminal_app\":\"$app\""
  fi
  if ! { printf '{"state":"%s","ts":%s%s}' "$state" "$ts" "$extra" >"$tmp" &&
    mv "$tmp" "$target"; } 2>/dev/null; then
    note "could not write $target (state '$state' lost)"
    rm -f "$tmp" 2>/dev/null || true
  fi
  case "$agent:$event" in :UserPromptSubmit | :Interrupt) forget_subagents ;; esac
  # After the state write, so that a dismiss sees either the state or the removed mark.
  if { [ "$reason" = "permission" ] || [ "$event" = "UserPromptSubmit" ]; } &&
    [ -e "$root/dismissed/$sid" ]; then
    rm -f "$root/dismissed/$sid" 2>/dev/null || true
  fi
fi

if [ -z "$sid" ] || [ -z "$prompt" ]; then
  exit 0
fi

case "$prompt" in
  /rename | /rename\ *)
    make_folder "$root/renamed" && : >"$root/renamed/$sid" 2>/dev/null
    exit 0
    ;;
esac

exit 0

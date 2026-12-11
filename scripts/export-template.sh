#!/bin/bash
# Export the public template: the tracked tree at HEAD, without the per-user files, audited for personal data.
#
#   scripts/export-template.sh <dest>
#
# It copies `git archive HEAD` without user/ (or $JOB_PIPELINE_HOME, when that's inside the repo) and
# docs/history/, into a staging folder, and audits that (scripts/export_audit.py). The audit uses the deny list
# in the user directory, `export-deny.txt`, which is never exported. Only a clean audit is copied into <dest>,
# so a failed run leaves <dest> as it was and can simply be run again. The output has no .git: publishing
# makes the single first commit.
#
# Refuses, writing nothing, when the working tree has uncommitted or untracked changes (the export is HEAD,
# so they'd be silently left out), when <dest> exists and isn't an empty folder, when <dest> is inside the
# repo, or when the deny list is missing.
#
# Exit codes: 0 exported; 1 refused or the audit failed (nothing written); 64 usage.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
[[ -x "$PY" ]] || PY="$(command -v python3)"

if [[ $# -ne 1 || -z "$1" || "$1" == -* ]]; then
  echo "usage: scripts/export-template.sh <dest>" >&2
  exit 64
fi
DEST="$1"

fail() { echo "export-template: $*" >&2; exit 1; }

changes="$(git -C "$ROOT" status --porcelain)"
if [[ -n "$changes" ]]; then
  echo "$changes" >&2
  fail "the working tree has changes (above): commit or remove them first; the export copies HEAD"
fi
if [[ -e "$DEST" ]]; then
  [[ -d "$DEST" ]] || fail "$DEST exists and isn't a folder"
  [[ -z "$(ls -A "$DEST")" ]] || fail "$DEST isn't empty: give a new or empty folder"
fi
dest_parent="$(cd "$(dirname "$DEST")" 2>/dev/null && pwd -P)" || fail "the folder above $DEST doesn't exist"
case "$dest_parent/$(basename "$DEST")/" in
  "$ROOT"/*) fail "$DEST is inside the repo: export somewhere outside it" ;;
esac

USER_HOME="$("$PY" "$ROOT/src/paths.py" home)"
DENY="$USER_HOME/export-deny.txt"
[[ -f "$DENY" ]] || fail "missing deny list $DENY (one personal term per line; see scripts/export_audit.py)"

EXCLUDES=(":(exclude)user" ":(exclude)docs/history")
case "$USER_HOME/" in
  "$ROOT"/user/*) ;;
  "$ROOT"/*) EXCLUDES+=(":(exclude)${USER_HOME#"$ROOT"/}") ;;
esac

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
git -C "$ROOT" archive --format=tar HEAD -- . "${EXCLUDES[@]}" | tar -x -C "$STAGE"

if ! "$PY" "$ROOT/scripts/export_audit.py" "$STAGE" --deny "$DENY"; then
  fail "nothing exported: fix the problems above, commit, and run it again"
fi

mkdir -p "$DEST"
cp -R "$STAGE"/. "$DEST"/
files="$(find "$DEST" -type f | wc -l | tr -d ' ')"
echo "exported $(git -C "$ROOT" rev-parse --short HEAD) ($files files) to $DEST"

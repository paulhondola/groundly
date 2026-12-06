#!/usr/bin/env bash
# Print what landed on origin/main since the last v* tag: the range, each merged PR
# (title + body), direct commits, commit-type counts, and decision/schema signals.
# Read-only: fetches, never tags or pushes.
set -euo pipefail

git fetch -q origin main --tags
last=$(git describe --tags --abbrev=0 --match 'v*' origin/main)
range="$last..origin/main"

echo "===== Range: $range ($(git rev-list --count "$range") commits)"
echo "===== origin/main: $(git rev-parse --short origin/main)"

echo; echo "===== Merged PRs (first-parent) ====="
git log --first-parent --merges --format='%s' "$range" \
  | sed -n 's/^Merge pull request #\([0-9]*\).*/\1/p' \
  | while read -r n; do
      echo; echo "----- PR #$n -----"
      gh pr view "$n" --json title,body,labels \
        -q '"Title: \(.title)\nLabels: \([.labels[].name] | join(", "))\n\n\(.body)"' \
        | head -c 1500  # ponytail: cap per PR; read the full body with gh pr view N if needed
    done

echo; echo "===== Direct commits on main (not via a PR) ====="
git log --first-parent --no-merges --format='- %h %s' "$range"

echo; echo "===== Commit types (all commits in range) ====="
git log --no-merges --format='%s' "$range" \
  | sed -E -e 's/^([a-z]+)(\([^)]*\))?(!)?:.*/\1\3/' -e '/^[a-z]+!?$/!s/.*/other/' \
  | sort | uniq -c | sort -rn

echo; echo "===== Breaking markers ====="
git log --no-merges --format='%h %s%n%b' "$range" | grep -E '^[0-9a-f]+ [a-z]+(\([^)]*\))?!:|BREAKING CHANGE' || echo "none"

echo; echo "===== Decisions and schema touched ====="
# A decision is new when its number is absent from the last tag's spec (amendments don't count).
decisions() { grep -E '^[0-9]+\. \*\*' | sed -E 's/^([0-9]+)\. \*\*([^*]*)\*\*.*/\1\t\2/'; }
git show "$last:docs/groundly-spec.md" | decisions | cut -f1 | sort > "${TMPDIR:-/tmp}/release-old-decisions"
git show "origin/main:docs/groundly-spec.md" | decisions | sort -n \
  | awk -F'\t' 'NR==FNR{old[$1]=1; next} !($1 in old){print "- new decision " $1 ": " $2}' \
      "${TMPDIR:-/tmp}/release-old-decisions" -
git diff "$last" origin/main -- groundly/core/store.py groundly/core/progress.py 2>/dev/null \
  | grep -E '^[-+].*USER_VERSION *=' || echo "no schema version change"

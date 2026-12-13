#!/usr/bin/env bash
# Decide which parts of the quick PR checks (.github/workflows/pr-checks.yml) a change needs.
#
# Usage: ci-changes.sh <base-sha> <head-sha>
# Writes python=true|false and web=true|false to $GITHUB_OUTPUT (or stdout when run by hand).
#
#   python: virtual-bench + studio/backend pytest and the frontend-fixture check
#   web:    studio/web lint, format, typecheck, build and Vitest
#
# Anything this script does not recognise runs both, so a new top-level folder is tested by
# default. Docs, Markdown and repo metadata run neither. studio/desktop/** is covered by the
# path-filtered desktop.yml workflow instead.
set -euo pipefail

base=${1:?base sha}
head=${2:?head sha}
out=${GITHUB_OUTPUT:-/dev/stdout}

if ! files=$(git diff --name-only "$base" "$head" 2>/dev/null); then
  echo "::warning::could not diff $base..$head; running every check"
  printf 'python=true\nweb=true\n' >> "$out"
  exit 0
fi

python=false
web=false
echo "Changed files:"
while IFS= read -r f; do
  [ -z "$f" ] && continue
  echo "  $f"
  case "$f" in
    docs/designs/*)                      python=true ;;   # tests load the dual-fan design from here
    studio/web/src/test/fixtures/*)      python=true; web=true ;;
    studio/web/scripts/*)                python=true; web=true ;;
    studio/web/*)                        web=true ;;
    studio/desktop/*)                    ;;               # desktop.yml builds and smoke-tests these
    docs/*|*.md|LICENSE)                 ;;
    .github/ISSUE_TEMPLATE/*|.github/dependabot.yml) ;;
    .github/*|VERSION)                   python=true; web=true ;;
    *)                                   python=true ;;
  esac
done <<< "$files"

echo "python=$python web=$web"
printf 'python=%s\nweb=%s\n' "$python" "$web" >> "$out"

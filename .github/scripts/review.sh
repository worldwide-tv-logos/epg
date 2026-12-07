#!/usr/bin/env bash
# The decisions of the daily review (review.yml) as a pull request, merged when the reviewer said `ready` (its
# structured output, REVIEW_OUTPUT), the gate (epg gate) did not hold, the tests pass here and check.yml passes on the
# branch. DRY_RUN=true: the report in the job summary and the diff in temp/review/changes.diff, nothing pushed.
# Only mapping/, rules/ and sources/ are committed. Not merged: left open, with the reason, and reported by the
# health workflow; held by the gate: label needs-human.
set -euo pipefail
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'

# What is merged is decided here, not by the reviewer (worldwide_tv_epg/gate.py): proof pages checked, changes
# without a decision of the ledger put back as on main, more than 10 removals held for a maintainer.
uv run epg gate
gate_hold=$(python3 -c 'import json; print(json.load(open("temp/review/gate.json"))["hold"])')

git add mapping rules sources
if git diff --cached --quiet; then
  echo "nothing to publish"
  [ -n "${GITHUB_STEP_SUMMARY:-}" ] && cat temp/review/report.md >> "$GITHUB_STEP_SUMMARY"
  exit 0
fi

# the reviewer's answer: the structured output of claude-code-action (state, notes); none: Claude did not finish
state=hold
notes="No answer from the reviewer (Claude did not finish): the cases without a decision come back at the next review."
if [ -n "${REVIEW_OUTPUT:-}" ]; then
  state=$(python3 -c 'import json, os; print(json.loads(os.environ["REVIEW_OUTPUT"])["state"])')
  notes=$(python3 -c 'import json, os; print(json.loads(os.environ["REVIEW_OUTPUT"]).get("notes", ""))')
fi
[ "$gate_hold" = True ] && state=hold
checks=passed
rm -f temp/gate/kind    # the gate is closed: Claude is done, the tests run as anywhere else
uv run ruff check . && uv run pytest -q && uv run epg sources > /dev/null || { checks=failed; state=hold; }
report="$(cat temp/review/report.md)

### Reviewer notes

$notes"

if [ "${DRY_RUN:-false}" = true ]; then
  {
    echo "## Dry run: nothing pushed nor merged"
    echo
    git diff --cached --stat | tail -1
    echo
    echo "Tests and ruff: $checks. Review: $state."
    echo
    echo "$report"
  } >> "${GITHUB_STEP_SUMMARY:-/dev/stdout}"
  git diff --cached > temp/review/changes.diff
  exit 0
fi

day=$(date -u +%F)
branch="review/$day"
title="Mapping review $day"
{
  echo "Daily review of the mapping by Claude (CLAUDE.md, \"Daily review of the mapping\"); the cases are in the"
  echo "\`review-summary\` artifact of [this run]($GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID)."
  echo
  git diff --cached --stat | tail -1
  echo
  echo "Tests and ruff: $checks. Review: $state."
  echo
  echo "---"
  echo
  echo "$report"
} | head -c 60000 > temp/pr-body.md

git switch -q -C "$branch"
git commit -q -m "$title"
git push -q -f origin "$branch"
number=$(gh pr list --head "$branch" --state open --json number --jq '.[0].number')
if [ -z "$number" ]; then
  gh pr create --head "$branch" --base main --title "$title" --body-file temp/pr-body.md > /dev/null
  number=$(gh pr view "$branch" --json number --jq .number)
else
  gh pr edit "$number" --body-file temp/pr-body.md > /dev/null
fi
echo "pull request #$number, review: $state, checks: $checks"
if [ "$gate_hold" = True ]; then
  gh label create needs-human --color d93f0b --description "held by the gate of the review: a maintainer looks"     > /dev/null 2>&1 || true
  gh pr edit "$number" --add-label needs-human > /dev/null 2>&1 || true
fi
[ "$state" = ready ] || { gh pr comment "$number" --body "Not merged: review $state, tests $checks."; exit 1; }
# A pull request opened with the workflow token starts no workflow: check.yml is started here on the branch, and
# the merge waits for it to pass.
gh workflow run check.yml --ref "$branch"
run=""
for _ in $(seq 30); do
  sleep 10
  run=$(gh run list --workflow check.yml --branch "$branch" --event workflow_dispatch --limit 1 \
        --json databaseId --jq '.[0].databaseId // empty')
  [ -n "$run" ] && break
done
if [ -z "$run" ] || ! gh run watch "$run" --exit-status --interval 15 > /dev/null; then
  gh pr comment "$number" --body "Not merged: check.yml did not pass on this branch (run ${run:-not started})."
  exit 1
fi
echo "check.yml passed on $branch (run $run)"
gh pr merge "$number" --squash --delete-branch

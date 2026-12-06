#!/usr/bin/env bash
# The decisions of the daily review (review.yml) as a pull request, merged when the reviewer said `ready`
# (temp/verdict.json), the tests pass here and check.yml passes on the branch. Only mapping/, rules/ and
# sources/ are committed. Not merged: left open, with the reason, and reported by the health workflow.
set -euo pipefail
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'

git add mapping rules sources
if git diff --cached --quiet; then echo "nothing to publish"; exit 0; fi

state=hold
report="No review recorded (Claude did not finish): the cases come back at the next review."
if [ -s temp/verdict.json ]; then
  state=$(python3 -c 'import json; print(json.load(open("temp/verdict.json"))["state"])')
  report=$(python3 -c 'import json; print(json.load(open("temp/verdict.json"))["text"])')
fi
checks=passed
uv run ruff check . && uv run pytest -q && uv run epg sources > /dev/null || { checks=failed; state=hold; }

# Every guide channel set to `none` by this review needs the page that proves it (mapping/proofs.csv, written by
# `epg alias ... none --proof <url>`): one edited by hand, or set on the feed data alone, is put back as it was on
# main (the case comes back at a later review); the other decisions are kept.
mkdir -p temp
git show HEAD:mapping/aliases.csv > temp/aliases-main.csv
unproven=$(python3 .github/scripts/unproven_none.py mapping/aliases.csv temp/aliases-main.csv mapping/proofs.csv)
if [ -n "$unproven" ]; then
  git add mapping/aliases.csv
  report="$report

Put back as on main, set to none without a proof page (epg alias ... none --proof <url>): $(echo "$unproven" | tr '\n' ' ')"
  if git diff --cached --quiet; then echo "nothing to publish once the unproven aliases are put back"; exit 0; fi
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

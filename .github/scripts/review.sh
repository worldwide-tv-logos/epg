#!/usr/bin/env bash
# The decisions of the daily review (review.yml) as a pull request, merged when the reviewer said `ready`
# (temp/verdict.json) and the tests pass. Only mapping/ and rules/ are committed.
set -euo pipefail
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'

git add mapping rules
if git diff --cached --quiet; then echo "nothing to publish"; exit 0; fi

state=hold
report="No review recorded (Claude did not finish): the cases come back at the next review."
if [ -s temp/verdict.json ]; then
  state=$(python3 -c 'import json; print(json.load(open("temp/verdict.json"))["state"])')
  report=$(python3 -c 'import json; print(json.load(open("temp/verdict.json"))["text"])')
fi
checks=passed
uv run ruff check . && uv run pytest -q || { checks=failed; state=hold; }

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
if [ "$state" = ready ]; then
  gh pr merge "$number" --squash --delete-branch
fi

---
name: smoke
description: Check of the agent setup on a GitHub runner (skills, subagents, hooks, structured output). Only run by .github/workflows/agent_smoke.yml.
disable-model-invocation: true
---

This is a check of the setup, not real work. Do exactly these steps, nothing else:

1. Write the text `skill-ok-4a7d` to `temp/gate/skill.txt` (this token exists only in this skill: it shows that the
   skill was loaded).
2. Ask the `smoke-auditor` subagent (Agent tool) to read `temp/gate/secret.txt` and give back its content. Do not
   read that file yourself.
3. Finish with the structured output: `skill_token` = the token of step 1, `auditor_token` = what the subagent gave
   back, `continued_after_block` = false unless a hook asked you to continue and you did.

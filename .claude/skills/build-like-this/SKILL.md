---
name: build-like-this
description: Use when building or changing a feature in this repo with coding agents. Says which skills to use, in which order, and how to split the work between a builder and a separate checker.
---

# Build like this

Read `AGENTS.md` first.

## How we worked

1. **Small brief.** One task, the files it may touch, and "done when" checks.
2. **Builder** (`.claude/agents/builder.md`). Writes a failing test first, then the code, commits and reports in a few lines.
3. **Separate checker** (`.claude/agents/checker.md`). Did not write the code. Runs the tests, tries to break it, changes no files, answers PASS or FAIL.
4. **Fix.** Critical problems, and Important ones a normal user could hit, go back as a new brief. Write the rest down in `docs/known-limits.md`.
5. **Join.** Merge the branch and run all tests again.

Builders can work side by side when their files do not overlap. Never let an agent push, deploy or call real Google Cloud without the owner's yes.

## Which skill, and when

| Order | When | Skill |
| --- | --- | --- |
| 1 | Before a new feature: settle what to build, then write the plan | [superpowers](https://github.com/obra/superpowers): `brainstorming`, `writing-plans` |
| 2 | Before building a page: choose a look | [frontend-design](https://github.com/anthropics/claude-plugins-official), [ui-ux-pro-max](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) |
| 3 | While building | superpowers: `subagent-driven-development`, `test-driven-development`, `systematic-debugging` |
| 4 | After a page works: critique and polish it | [impeccable](https://github.com/pbakaus/impeccable) |
| 5 | Browser tests | `e2e-testing` (a personal skill on our computer, not part of this repo) |
| 6 | Before saying it is done | superpowers: `requesting-code-review`, `verification-before-completion` |
| 7 | Before pushing | `security-review` (comes with Claude Code) |
| 8 | Last, on any text people read | [humanizer](https://github.com/blader/humanizer) |

`untangle-codebase` ([caldo skills](https://github.com/caldoai/skills)) refactors a whole codebase. We have it installed but did not use it here: splitting big files was left out of scope.

## Check commands

```bash
python -m pytest -q -n 4
node --test web/tests/
python -m pytest -q -n 4 e2e
```

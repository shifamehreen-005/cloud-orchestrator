# Cloud Orchestrator: from hackathon project to a tool anyone can use

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development, one task at a time.
> On approval, copy this file to `docs/superpowers/plans/2026-12-30-public-website.md`.

## Context

Setting up Google Cloud is hard for beginners. This project lets someone describe what they want in plain English, see a plan, approve it, and have it built in **their own** Google Cloud account.

The goal is a live website that uses each visitor's own keys safely, and a repo as clean as Lost in Forecast that people can read, run, test and build on. Your fork comes first, then MNS1007's repo.

What I found:

- **Your branch is behind, but easy to update.** `swarm/integrate` matches GitHub, and everything on it is already in `swarm2/base` (PR #21), which adds the web app, ADK 2.17.1 and more services. Your 4 unsaved edits merge cleanly. That newer code passes all 700 offline tests.
- **The web app is for one local user.** It has one shared chat and uses the credentials of the computer it runs on. Online, visitors would see each other's chats and act with your login.
- **The old deploy files are unsafe.** The `Dockerfile` copies `creds/` into the image, and the deploy script publishes the app with no login.
- **Real keys are in public git history,** on both repos: 4 service-account private keys and some Gemini keys.
- **An eval harness exists** (`evals/`, with the dorm scenario, 19 report scenarios and multi-turn chats) but has no saved live results.

## Decisions

| Topic | Choice |
|---|---|
| Branch | Stay on `swarm/integrate`. Commit your 4 edits, then merge in `swarm2/base`. Pushing updates PR #20 |
| Hosting | **Render free plan** first, like Lost in Forecast. Cloud Run only if Task 2 shows it doesn't fit |
| Google Cloud account | **Yes, visitors use their own.** They paste a temporary access code from Google Cloud Shell that lasts about an hour. We never ask for a password or key file |
| Agents | A different agent for each task, in order. Tasks marked **R** also get a separate reviewer |
| Untangle extras | Remove comments that only restate code: yes. Remove tests: no |
| "Workflows" skill | Not installed under that name. superpowers' subagent-driven-development does what you described |

**After every task I'll tell you** what changed, why, how we know it works, and one or two sentences you can use to explain it.

## Rules for every task

- Write the failing test first. All tests pass before the next task starts (`pytest -n 4`).
- Automated tests never call real Google Cloud or Gemini. Use `orchestrator_core.testing.fake_runner()` and `cloud_orchestrator/fake_llm.py`.
- Secrets never go into a URL, cookie, browser storage, log, file, AI prompt or command-line argument.
- Online (`PUBLIC=1`), the server never uses credentials of its own. No visitor credential, no action.
- Paid and destructive steps always need a clear yes.
- Running it locally with `.env` keeps working.
- Docs use simple words, short bullets, no filler, and no claim we haven't tested.

**ACID and OOP, honestly.** ACID describes databases, and Google Cloud can't undo a set of steps as one transaction. The useful parts carry over: check the whole plan before starting, make each step safe to repeat, keep visitors separate, and record what was built so it can be continued or cleaned up. For OOP: small classes with one job each, and no class where a function is enough.

## How credentials stay safe

Same idea as `forecast-valley/key.js` in Lost in Forecast:

1. The Gemini key and Google Cloud code live only in the open tab's memory.
2. They go over HTTPS as headers, only with requests that need them.
3. The server uses them for that one request, then drops them.
4. A random cookie identifies the chat. It holds no secret.

| Event | What is erased |
|---|---|
| Tab closed or reloaded | Keys at once; the page tells the server to delete the chat |
| 30 minutes without use | Keys in the tab and the chat on the server (also covers a crash) |
| Remove or Disconnect clicked | That credential, at once |
| Google Cloud code expires | The page asks for a new one |

The site will say plainly that the code gives it the visitor's own access until it expires, and that anything built stays in their account.

## Part 1: Clean base

### Task 0: Turn off the leaked keys (you)
Must be done before the site goes public.
- [ ] Google Cloud console > IAM > Service Accounts > Keys: delete every key ever stored in `creds/worker.json`, together with whoever owns that project
- [ ] APIs & Services > Credentials: delete the old Gemini keys
- [ ] Check billing and audit logs for anything you don't recognise

I'll list which commits hold them, never the keys. I won't rewrite history: it breaks teammates' copies and can't undo what was already copied.

### Task 1: Update the branch
- [ ] Commit your 4 edits, merge `origin/swarm2/base`, build a fresh environment (yours has the old ADK), run all tests
- [ ] Bring in the 3 commits that are only on MNS1007's `main`
- [ ] Add a CI scan that blocks new secrets

### Task 2: Check that Render free can run it
Early, because it decides the hosting.
- [ ] Build a small safe image and run it with a 512 MB limit and one build at a time. Measure memory at start and during `gcloud` commands. Confirm Render's current free memory limit first, as its pages were unclear
- [ ] Fits: Render. Doesn't fit: I show you the numbers and we decide on Cloud Run together

Docker Desktop must be running for this.

### Task 3: Remove clutter
- **Remove if nothing uses it:** `api/`, `vercel.json`, `app.py`, `test_open_dag.py`, `auth_agent.py`, stray `.pyc` and `.DS_Store`
- **Move to `docs/history/`:** `PLAN.md`, `SWARM2_SUMMARY.md`, `UPGRADE_*.md`, `PLANNER_GUARD_INTEGRATION.md`
- [ ] Keep the rules still in force in `AGENTS.md`. If a file holds something unexpected, ask you first

### Task 4: Untangle the code (R)
Uses the untangle-codebase method: list every problem first, then fix.
- [ ] Split `orchestrator_core/server.py` (743 lines) into `orchestrator_core/web/`: `app.py`, `sessions.py`, `events.py`, `snapshot.py`, `console_links.py`
- [ ] Split `planner.py` (1114) and `guard_agent/tools/check.py` (1079) by job; share repeated service helpers
- [ ] Behaviour stays the same; the 700 tests prove it

## Part 2: Safe for many visitors

### Task 5: Give every visitor a private session (R)
- Produces: `SessionStore.get_or_create(id)`, `.end(id)`, `.sweep(now)`; `settings.current()` replaces direct `os.environ` reads in planner, guard, worker and naming
- [ ] Tests: two visitors never see each other's chat or events; idle sessions go after 30 minutes; one slow build doesn't block others
- [ ] Limits per visitor and overall

### Task 6: Bring your own Gemini key (R)
- Files: new `orchestrator_core/credentials.py`, `cloud_orchestrator/models.py`, planner. Adds `POST /api/key/check`
- ADK keeps its Gemini client between requests, so a small `Gemini` subclass builds one per request
- [ ] Tests: no key means refused; the server's key is never used online; parallel visitors use their own; the key never appears in logs, events or errors; a key pasted into chat is refused

### Task 7: Connect Google Cloud (R)
- Files: `orchestrator_core/runner.py`, `services/firestore.py`, `cloud_sql.py`, `vertex.py`, `gke.py`, worker. Adds `POST /api/gcp/check`, which lists the visitor's projects to choose from
- [ ] Pass the code to `gcloud` and `bq` through the child process environment (`CLOUDSDK_AUTH_ACCESS_TOKEN`), with a temporary config folder deleted afterwards
- [ ] Services that use Python clients get the visitor's credentials directly, or say "not supported online"
- [ ] Tests: no code means nothing runs; the code is never in a command line; only the chosen project is touched; closing the tab stops before the next step; an expired code mid-build reports what was built and can continue

## Part 3: Easy to use

### Task 8: Design and wording
ui-ux-pro-max for the design, humanizer for the words.
- Flow: **Add key > Connect Google Cloud > Say what you want > Check plan and cost > Build > Clean up**
- [ ] First-timer help: how to get a Gemini key, a Google Cloud project and an access code, and what billing means
- [ ] A sample run that needs no keys, so anyone can look around
- [ ] Show you a preview and **wait for your OK**

### Task 9: Build the interface (R)
- Files: `web/index.html`, `style.css`, `key.js`, `gcp.js`, `chat.js`, `panels.js`. Plain JavaScript, no build step
- [ ] Clear messages for a wrong key, no quota, no project, no billing, expired code, or a restarted server
- [ ] Works on phones, by keyboard and with a screen reader; no scripts from other sites

## Part 4: Prove it works

### Task 10: Browser tests (R)
Playwright in `e2e/`, with fake Gemini and fake Google Cloud.
- [ ] The full journey, two visitors at once, every row of the erase table, and a search for leaked secrets in storage, cookies, page and logs

### Task 11: Eval harness (R)
Extends `evals/`. Pass marks are set before the first run.
- [ ] Add scenarios: beginner wording, vague requests, typos, Spanish, changed minds, unsafe names, prompt injection, "make it free", very large requests
- [ ] Three levels: **offline** (free, in CI), **plan only** (real Gemini, builds nothing), **live** (builds free resources in a test project, checks they exist, deletes them)
- [ ] **One agent vs several:** the same scenarios on one all-in-one agent and on our planner, guard and worker. Compare correct plans, unsafe actions, tokens and time, and publish the result even if several agents don't win

The last two levels need your Gemini key and a test project, entered by you. I'll show the expected cost first.

### Task 12: Security and code review (R)
Fresh agents that wrote none of the code.
- [ ] `security-review` on the whole branch. Try to read another visitor's chat, leak a key through an error, inject commands, and inject HTML through a resource name
- [ ] Check security headers, request limits and dependencies
- [ ] Full code review; every finding fixed test-first, then reviewed again

## Part 5: A repo worth studying

### Task 13: Evidence and docs (R)
Same shape as Lost in Forecast, with every page linked from the README.

| File | What it answers |
|---|---|
| `README.md` | What is it, video, live link, try it, run it, where to look, limits |
| `docs/evidence.md` | Why Google Cloud is hard for beginners, and what research says about one agent vs several. Each source marked strong or weak |
| `docs/how-it-works.md` | Architecture, and why each choice was made |
| `docs/from-hackathon-to-now.md` | June 2025 hackathon version vs today: what changed and why, crediting the team |
| `docs/problems-we-fixed.md` | What broke, how we found it, the fix, the test that catches it |
| `docs/security.md` | What happens to your key and account |
| `docs/run-it-yourself.md` | Run locally, use your own keys, deploy your own copy |
| `docs/build-on-it.md` | Add a Google Cloud service, step by step |
| `docs/test-results.md` | Every test and eval, and what they don't prove |
| `docs/next-steps.md` | What comes next, and what to do when something fails |

- [ ] Replace the overlapping `SETUP.md`, `DEPLOYMENT.md`, `docs/USER_GUIDE.md`, `ui.md` and `TESTING.md`
- [ ] Follow the instructions from a clean copy, exactly as written

**First research notes.** Flexera's 2026 survey supports cloud *cost* as the top challenge; a skills-gap figure I found is second-hand and needs checking. I found no study of beginners setting up Google Cloud yet. A Berkeley paper (arXiv 2503.13657) says several agents often gain little over one. So the docs will argue for the separate guard on safety grounds and rely on Task 11 for numbers.

### Task 14: Architecture diagram and skill file
- [ ] Diagrams in Mermaid, in the forecast style: yellow for AI, blue for ordinary code. One shows the journey, one shows where a key goes
- [ ] `.claude/skills/build-like-this/SKILL.md`: the skills used here, when to use each, their order, the review steps, and links to install them

## Part 6: Go live

### Task 15: Deploy to Render (needs you)
Only after Tasks 0 and 12.
- [ ] Add `render.yaml` with `PUBLIC=1` and no secrets. You connect Render to your fork
- [ ] Try it with your own key and one small free resource, then clean up
- [ ] Say on the page that the first visit can take about a minute, because free Render sites sleep

### Task 16: Demo video
- [ ] Record the live site in about 3 minutes, with captions and no keys on screen. You approve the script first
- [ ] You drag the file into GitHub, which creates the link the README needs

### Task 17: Final check, then MNS1007's repo
- [ ] Run everything again from a clean copy and fix what's left
- [ ] You approve your fork; PR #20 is ready to merge
- [ ] Then open one pull request to `MNS1007/cloud-orchestrator`. I ask you before opening it, and I don't merge it

## How we'll know it's done

- All offline tests, browser tests and offline evals pass in CI
- With no visitor credentials, the online version refuses every chat and build
- The image and new commits hold no secrets
- A live run on Render built, showed and cleaned up a real resource. Until then, "works with real Google Cloud" is unproven
- Someone new can follow the README without help

## Cost

About 16 implementer agents and 10 reviewers will use a lot of your Claude usage. Each part leaves something working, so you can pause after any of them.

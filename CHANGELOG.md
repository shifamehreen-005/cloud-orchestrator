# Changelog

No action is `stable`. Offline work does not prove a live create.

## Unreleased

### Fixed after the test report

| Finding | Fix | Task |
| --- | --- | --- |
| Three lists drifted apart, so missing actions were skipped and the run still reported success | One action registry; unknown actions are `not_supported` | P, W |
| Shell commands built from chat text | Argument lists only, no shell | W, S1-S17 |
| Sticky session flags made follow-ups do nothing | Create intent is decided every turn | P, W |
| Secrets copied into results and logs | Redaction; secret values go on stdin | W, S5 |
| A 409 on bucket create was read as "yours" | The bucket must be listed in your project | S1 |
| Guard enabled APIs and could create budgets | Guard only reads | G |
| Service-account key files in setup | Your own Google login | D, H |
| No live eval or maturity labels | Eval harness and labels | E |

### Added

- Local web page, live diagram, and terminal logs.
- GKE, Vertex AI, Dataflow, Dataproc and Cloud Deploy plugins (experimental, paid).
- ADK 2.17.1: the root agent is a `Workflow`.
- Nothing is built without a yes to the plan that was shown. Paid and destructive steps need their own words.
- CI scan for new secrets.

### Removed

- The unused Vercel demo and Agent Engine launcher.
- Old planning and summary docs, replaced by the pages in `docs/`.

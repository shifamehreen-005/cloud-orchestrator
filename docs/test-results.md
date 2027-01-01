# Test results

## Automated tests

Run on commit `bf4e831` on 2026-12-31: 0 failed.

| Kind | Passed | What it proves | What it does not prove |
| --- | --- | --- | --- |
| Python tests (`pytest`) | 4329 | The code does what each test says, with a fake Google Cloud and a scripted model | That real Google or real Gemini behaves the same way |
| Page code tests (`node`) | 117 | The page's own logic, such as costs, keys and the plan graph | What a person sees in a browser |
| Browser tests | 73 | Journeys through the page in a real browser | Other browsers, phones and screen readers |

No automated test uses a real login, a real project or Gemini. A pass does not mean a real project changed.

## Reviews by a separate checker

A second agent, which did not write the code, tried to break it. It found real bugs that the tests had passed. See [Problems we fixed](problems-we-fixed.md). A review shows what one checker found, not that nothing else is wrong.

## Real chats

Beginner messages went to the website with real Gemini. Building was off and nobody said yes.

| Round | Commit | Chats | Messages | Middle time per reply | Slowest | Errors |
| --- | --- | --- | --- | --- | --- | --- |
| 3 | `3125885` | 30 | 34 | 20.2 s | 117.0 s | 0 |
| 4 | `a738ab4` | 35 | 56 | 1.6 s | 8.2 s | 0 |
| 5 | `f9d32df` | 36 | 58 | 1.4 s | 16.1 s | 0 |

Rounds 3 and 4 did not send the same messages, so the times are not a strict before and after.

- **Round 3** found that plans took 42 to 117 seconds, and that "let my friend see my bucket" planned to open the bucket to everyone. Off-topic and unsupported requests got good answers.
- **Round 4** found 8 things to fix. After the fixes, the chats they touched were run again (29 messages) and the fixed items worked. Two smaller faults were left. See [Known limits](known-limits.md).
- **Round 5** ran after the security and beginner fixes. It found two small things, now fixed: "put it in europe" was refused, and a repeated answer sounded cold.

These chats show how the planner answered on those messages. They do not show how often Gemini picks the right pieces, and they built nothing. Two small fixes made after round 5 were tested with a scripted model only.

## Speed of the safety check

Timed with real Google, building off: a first plan went from 53.2 s to 18.9 s. Other programs were working on the computer at the time.

## Real builds

On 2026-12-31, commit `4c9d8c3`, with real Gemini and a real Google Cloud project, through the website's server on the owner's computer:

- **Built:** a storage bucket, a message topic, a subscription, a service account and a secret. All 5 worked, in 59 seconds.
- **Checked with Google:** all 5 were there, the bucket was private, and the secret held the dummy password we typed in the box.
- **Removed:** all 5 by asking in the chat, in 40 seconds. One more topic was built and removed with "Remove everything". Nothing was left.

It was one run with small pieces. It does not cover paid pieces, a visitor's own key and code, or clicking in a browser.

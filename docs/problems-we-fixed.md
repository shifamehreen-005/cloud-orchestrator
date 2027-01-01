# Problems we fixed

Ten of the most useful ones. Each has what went wrong, how we found it, and the fix with its test. All of the tests use a fake Google Cloud.

### 1. A yes with a hidden word

- **Wrong:** "yes DummyPass-123" had the password hidden to "yes ***", which was read as a plain yes and built the plan.
- **Found:** a security review tried it, and also ran a delete from a second tab this way.
- **Fix:** a message with a hidden word is never a yes. Test: `test_a_yes_with_a_hidden_word_builds_nothing` in `tests/test_page_yes.py`.

### 2. A delete you took back came back

- **Wrong:** after "keep demo-shop", code put the delete of that database server back into the plan.
- **Found:** a security review, with several ordinary ways of saying it.
- **Fix:** code never puts back a delete, a paid piece, access or anything public. Test: `cloud_orchestrator/agents/orchestrator/tests/test_never_put_back.py`.

### 3. The owner's Google token in gcloud's log

- **Wrong:** asking gcloud for a short-lived token also wrote the token into gcloud's own log file on disk.
- **Found:** a checker ran the command with a made-up token and searched the logs.
- **Fix:** file logging is off for that call. Test: `test_gcloud_keeps_the_token_out_of_its_own_log_file` in `tests/test_google_http.py`.

### 4. One password could freeze the site

- **Wrong:** a password full of backslashes kept the code that hides passwords busy, and the site stopped answering.
- **Found:** a security review, against a running server.
- **Fix:** hiding uses plain string search. Test: `test_hiding_a_password_of_signs_is_quick` in `tests/test_secret_nets.py`.

### 5. A first plan took 53 seconds

- **Wrong:** the safety check started gcloud again for each question, about 6 seconds a start.
- **Found:** timing it with real Google.
- **Fix:** ask Google over HTTPS with one token. Measured: 53.2 s to 18.9 s. Test: `test_one_start_of_gcloud_for_a_plan_and_none_for_the_next` in `tests/test_google_http.py`.

### 6. The same question again

- **Wrong:** nothing stopped the chat from asking a question you had already answered.
- **Found:** the owner asked about it, and reading the code showed no guard.
- **Fix:** code checks every question before it is sent and keeps what was asked. Test: `cloud_orchestrator/agents/orchestrator/tests/test_never_ask_twice.py`.

### 7. A first message could build

- **Wrong:** messages such as "build it" built pieces with no plan shown and no yes.
- **Found:** a checker sent first messages and watched the commands.
- **Fix:** code, not the model, decides what is a yes, and only for a plan already shown. Test: `test_a_first_message_never_builds` in `cloud_orchestrator/agents/orchestrator/tests/test_consent.py`.

### 8. "Created" when nothing ran

- **Wrong:** the chat could repeat old results and say a piece was created or deleted when no command ran.
- **Found:** a checker counted the commands behind each reply.
- **Fix:** each run looks again and keeps no old results. Test: `cloud_orchestrator/agents/orchestrator/tests/test_no_replay.py`.

### 9. Clean-up could delete someone else's piece

- **Wrong:** if a piece was removed and someone made a new one with the same name, clean-up could delete the new one.
- **Found:** a checker remade pieces in the fake cloud and ran clean-up.
- **Fix:** delete only with proof, such as a random label or Google's own id. Test: `test_a_piece_someone_else_made_under_the_same_name_is_left_alone` in `tests/test_clean_up.py`.

### 10. Sharing with a friend opened the bucket to everyone

- **Wrong:** "let my friend see my bucket" planned public access for the whole internet.
- **Found:** real chats with Gemini.
- **Fix:** ask for the friend's email, and plan public access only when your words say public. Test: `cloud_orchestrator/agents/orchestrator/tests/test_public_only_when_asked.py`.

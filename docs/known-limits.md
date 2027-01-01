# Known limits

## Not tried

- Paid and big pieces (such as Cloud SQL, virtual machines, GKE, Vertex AI and Dataflow) were not tried with real Google.
- Only small, usually $0 pieces were built for real, once. See [Test results](test-results.md).
- The Docker image was not built, and Render was not tried.
- `start.py` was tried on Windows only.
- No saved result shows the website's Connect step with a visitor's real Gemini key or Google Cloud code.

## Chat

- English only.
- A question worded very unusually can be asked again.
- A place name the code does not know ("put it in iowa") can leave the older region. The plan shows the region, so read it.
- The chat can repeat the same long reply, or ask a question you did not need.
- Type passwords only in the box on the plan. The code tries to catch one typed in the chat, but it can miss it.
- `adk web` has no password box, so it skips a piece that needs one.

## Building and removing

- Some pieces cannot be proved to be yours, so clean-up asks you to check them yourself. See [Run it yourself](run-it-yourself.md#clean-up).
- If Google makes a piece and then answers "permission denied" while the tool waits, the piece is not put on the clean-up list.
- Monitoring alerts need a newer Google Cloud CLI: version 526.0.1 does not have the command, 566.0.0 does.
- One project at a time.

## On a website

- After a reload, "Remove everything" comes back only in the same tab and within 5 minutes. Later, delete the pieces in Google Cloud. The page says so.
- If you connect with another project, the list of older pieces shows the new project's name.
- After 30 minutes without use, a message can say your key is still in the box. It is not.
- BigQuery, Vertex AI, Dataflow, Dataproc, Cloud Deploy, log exports and file uploads don't work online yet.
- The Google Cloud code runs out after about an hour.
- Chats and lists live in the server's memory. A restart forgets them, and the server must run as one program.
- Someone with a working key who sends very many long messages can slow the site for others.
- The limit on key checks per visitor relies on an address header from Cloudflare, which sits in front of Render. Check after deploying that it arrives.

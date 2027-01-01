# From hackathon to now

The project started at the Google Agent Development Kit Hackathon, built by Shifa Mehreen, Swapnita Sahu, Sneha Vellelath and Nithin Skantha M. It was then rebuilt to be safer and more honest.

| Then | Now | Why |
| --- | --- | --- |
| Gemini 2.5 Flash | `gemini-3.5-flash-lite` by default | The old model was shut down |
| Separate GKE and Vertex AI agents, a YAML list | One worker and one action registry | Lists drifted apart |
| Some steps skipped but reported as success | Every step has an honest status | You need to know what exists |
| Shell commands built from text | Argument lists and name checks | Chat text could inject commands |
| Service-account key file | Your own Google login | Keys leak |
| Guard could change the project | Guard only reads | Checking should be safe |
| Developer chat only | Local web page plus `adk web` | Easier to follow |
| No approval pause | Approval for paid or destructive steps | Avoid surprise bills and loss |

## Hackathon version: architecture

![Hackathon version architecture](architecture.png)

## Hackathon version: tech stack

![Hackathon version tech stack](tech-stack.png)

For the current design see [How it works](how-it-works.md).

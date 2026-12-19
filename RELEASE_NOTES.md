# Agentnik v0.13.5

- **Longer coding context.** Desktop and terminal Code now save up to 16 million characters each for the previous task and final answer. Desktop Code starts with **Send previous context** checked. Clear it before a follow-up if you want to omit that context from the selected model request.
- **Fewer automatic summaries.** Desktop Code uses the configured model window and coding byte budget to decide when to summarize. Older clipped answers cannot be recovered from saved context.
- **Project trust.** Code remembers trust for the selected folder and checks its identity when reopening a session. Privileged tools require a trusted project.
- **Downloads and API testing.** Code can download files without a shell and make HTTP requests with Web enabled. Configure a specific origin for private API testing. Requests that can change server state require review.

Install either interface on Python 3.11 or newer:

```sh
python -m pip install "agentnik[desktop]==0.13.5"
python -m pip install "agentnik[terminal]==0.13.5"
```

The unsigned Windows x64 ZIP includes both `Agentnik.exe` and `Agentnik-Terminal.exe`. Verify its SHA-256 sidecar, extract the complete archive, and keep the shared `_internal` directory next to both launchers. The terminal remains a preview. See the [terminal guide](https://github.com/nikspence/agentnik/blob/v0.13.5/TERMINAL_CODE.md).

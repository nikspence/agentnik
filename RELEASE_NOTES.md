# Agentnik v0.13.8

- **Faster typing in Chat and Code.** Draft saves are grouped while you type. Editing a prompt or receiving background Code activity updates just the affected History row, keeping typing and backspacing responsive with multiple tabs open.
- **Automatic project downloads.** With Web enabled, `download_file` can save a public URL to a new project file without an approval prompt. Downloads stream to disk without a fixed size cap. Disk space, filesystem limits, timeouts and run deadlines still apply. Existing files are protected. The `http_request` tool and HTTP target controls have been removed.
- **Image inspection.** When context is tight, `view_image` can release earlier image data while retaining text history, then send a labeled preview if the new image still exceeds the budget. Original files stay unchanged.
- **Clearer tool errors.** `read_file` explains why a file could not be read and suggests next steps. `write_note` describes the 4,000-character limit and reports how much to shorten an oversized note.
- **Model failures and token usage.** Code explains recognized provider errors and suggests recovery steps. Run summaries separate the last model request's token counts from cumulative usage, including usage reported on failed requests.

[Coding guide](https://github.com/nikspence/agentnik/blob/v0.13.8/CODING_GUIDE.md)

Install either interface on Python 3.11 or newer:

```sh
python -m pip install "agentnik[desktop]==0.13.8"
python -m pip install "agentnik[terminal]==0.13.8"
```

The unsigned Windows x64 ZIP includes both `Agentnik.exe` and `Agentnik-Terminal.exe`. Verify its SHA-256 sidecar, extract the complete archive, and keep the shared `_internal` directory next to both launchers. The terminal remains a preview. See the [terminal guide](https://github.com/nikspence/agentnik/blob/v0.13.8/TERMINAL_CODE.md).

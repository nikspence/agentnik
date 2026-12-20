# Agentnik v0.13.6

- **Fewer approval prompts in desktop Code.** Project file changes, including deletions and moves, apply without per-file approval even when the project is untrusted. In trusted projects, Code can generate images without a separate prompt for each image. Image requests may incur provider charges.
- **Web respects your approval settings.** Enabling Web no longer forces individual reviews for project edits, shell commands, or subsequent operations covered by a run-wide MCP or local Git approval. Terminal Code keeps its selected review mode.
- **Project trust still controls execution.** Shell commands require a trusted project and default to asking for approval. Desktop changes outside the project still require review.
- **Coding context is unchanged.** The longer saved context and checked-by-default **Send previous context** option from v0.13.5 remain in place.

Install either interface on Python 3.11 or newer:

```sh
python -m pip install "agentnik[desktop]==0.13.6"
python -m pip install "agentnik[terminal]==0.13.6"
```

The unsigned Windows x64 ZIP includes both `Agentnik.exe` and `Agentnik-Terminal.exe`. Verify its SHA-256 sidecar, extract the complete archive, and keep the shared `_internal` directory next to both launchers. The terminal remains a preview. See the [terminal guide](https://github.com/nikspence/agentnik/blob/v0.13.6/TERMINAL_CODE.md).

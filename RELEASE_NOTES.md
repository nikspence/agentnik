# Agentnik v0.13.3

- **Local MCP environment variables.** Set or override variables for each local command-line server. Values marked **Credential** are masked and stored in the OS credential manager. Existing environment-name mappings still work.
- **MCP precedence stays out of workspace tools.** Project, machine, Git, and shell tools run independently of MCP discovery. **MCP First** still applies to actual conflicts with web, calculator, and data analysis tools.
- **Fewer patch retries.** Agentnik preserves verified read ranges after its own patches, returns updated lines, and provides a suggested read or search after a rejection. External file changes still invalidate stale reads.
- **Desktop machine scope.** The Code pane's **File scope** selector enables absolute-path file tools. Desktop machine edits and creations require review.
- **Subagent approvals.** Starting a subagent and giving it bounded project-file snapshots no longer prompt. Publishing staged output follows the ordinary file approval mode.
- **Local model connections.** Agentnik discovers LM Studio on its default port. Existing native Ollama Chat tabs use the current saved context limit without reopening, and Ollama Responses failures explain the server-side context setting.

Install either interface on Python 3.11 or newer:

```sh
python -m pip install "agentnik[desktop]==0.13.3"
python -m pip install "agentnik[terminal]==0.13.3"
```

The unsigned Windows x64 ZIP includes both `Agentnik.exe` and `Agentnik-Terminal.exe`. Verify its SHA-256 sidecar, extract the complete archive, and keep the shared `_internal` directory next to both launchers. The terminal remains a preview. See the [terminal guide](https://github.com/nikspence/agentnik/blob/v0.13.3/TERMINAL_CODE.md).

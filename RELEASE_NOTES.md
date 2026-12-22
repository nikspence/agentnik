# Agentnik v0.13.7

- **Background shell jobs.** Ask Code to start a command in the background and check its progress on later turns. Use **Shell jobs** on desktop or `/jobs` in the terminal to list jobs, inspect recent output and exit codes, or stop a job. Closing the session stops its jobs.
- **Configurable shell timeout.** Shell and test commands still default to 30 minutes. For long training jobs, open **Settings > Code and goal limits** and set both the shell timeout and run or goal step time to **0 (Unlimited)**. In goal mode, also set goal active time to 0.
- **Terminal settings.** Use `/settings limits shell_seconds unlimited` and `/settings limits turn_seconds unlimited` for long jobs. Use `/jobs output ID` to read the latest 32,000 bytes of combined output. Save full logs and training checkpoints to disk.

[Background jobs and training guide](https://github.com/nikspence/agentnik/blob/v0.13.7/CODING_GUIDE.md#background-shell-jobs)

Install either interface on Python 3.11 or newer:

```sh
python -m pip install "agentnik[desktop]==0.13.7"
python -m pip install "agentnik[terminal]==0.13.7"
```

The unsigned Windows x64 ZIP includes both `Agentnik.exe` and `Agentnik-Terminal.exe`. Verify its SHA-256 sidecar, extract the complete archive, and keep the shared `_internal` directory next to both launchers. The terminal remains a preview. See the [terminal guide](https://github.com/nikspence/agentnik/blob/v0.13.7/TERMINAL_CODE.md).

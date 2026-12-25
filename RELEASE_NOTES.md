# Agentnik v0.13.9

- **Longer coding runs.** New runs default to 24 hours. In **Settings → Code and goal limits…**, choose **Set unlimited** to remove the run or goal step deadline. Existing saved limits stay in place. Separate model, shell and goal limits still apply.
- **Automatic context compaction.** During a coding run, Code keeps the task, guidance, progress and recent exchanges when it trims older tool history. By default, compaction starts at an estimated 70% of the configured model window or 75% of the retained context byte budget. Set the connection's context limit to match your model.
- **Resume after a failure.** Desktop Code saves progress during a run so you can continue with recent edits, plans and updates after a model error. For older failed runs, use **Coding context… → Recover last run** when available. Review the recovered activity and prompt before saving. Recovery covers only the latest recorded run and cannot restore missing attachments.

[Coding guide](https://github.com/nikspence/agentnik/blob/v0.13.9/CODING_GUIDE.md)

Both interfaces require Python 3.11 or newer.

```sh
python -m pip install "agentnik[desktop]==0.13.9"
python -m pip install "agentnik[terminal]==0.13.9"
```

The unsigned Windows x64 ZIP includes both `Agentnik.exe` and `Agentnik-Terminal.exe`. Verify its SHA-256 sidecar, extract the complete archive, and keep the shared `_internal` directory next to both launchers. The terminal remains a preview. See the [terminal guide](https://github.com/nikspence/agentnik/blob/v0.13.9/TERMINAL_CODE.md).

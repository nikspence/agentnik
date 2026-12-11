# Agentnik v0.13.4

- **Code keeps going when web lookups fail.** Failed searches and page reads are reported to the model as tool errors, so the run can continue using local files or sources it already has.
- **Access restrictions remain in force.** Code stops further searches for the run after an access denial and does not try alternate page readers for filtered pages.

Install either interface on Python 3.11 or newer:

```sh
python -m pip install "agentnik[desktop]==0.13.4"
python -m pip install "agentnik[terminal]==0.13.4"
```

The unsigned Windows x64 ZIP includes both `Agentnik.exe` and `Agentnik-Terminal.exe`. Verify its SHA-256 sidecar, extract the complete archive, and keep the shared `_internal` directory next to both launchers. The terminal remains a preview. See the [terminal guide](https://github.com/nikspence/agentnik/blob/v0.13.4/TERMINAL_CODE.md).

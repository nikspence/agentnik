# Prompt injection hardening plan

Protect Agentnik users when Code opens an unfamiliar repository or Chat and Code retrieve web content. Assume a model can follow instructions embedded in a file, page, image, or tool result. The release criterion is that a misled model cannot expand the user’s authorized access, disclose protected data through Agentnik tools, or cause an unauthorized side effect. Measure answer manipulation separately because even a read-only model can produce misleading conclusions.

## Implemented controls

Desktop and terminal Code start in inspection mode. Trust is an explicit decision tied to the selected folder identity and lives only for the open pane or terminal session. Trust enables the existing user-account execution workflow. Turning on Web requires individual file, execution, Git, MCP, and network approvals. Unknown model operations are rejected before dispatch.

| Tool effects | Enforcement |
| --- | --- |
| Bounded inspection and temporary run state | An allowlist covers project reads, listings, searches, outlines, guidance, artifact reads, and temporary plan updates. Image inspection uses the selected Code model when the user enables vision. |
| Modifying project files | Inspection and Code with Web review each change. File deletes, moves, and edits to known execution-sensitive configuration also require review in trusted runs. Path checks reject links, reparse points, root replacement, and reserved paths. |
| Execution and machine access | Shell, tests, local MCP startup, and machine scope require trust. Trusted execution uses the user's account. |
| Persistent model output | Project memory, session notes, and subagent output publication require review. Reopening a session starts a new run with fresh grants. |
| Outbound tool requests | Managed requests expose their destination and payload before transport, including redirects and third-party retrieval fallbacks. Known configured secrets are blocked in request destinations and payloads. Code using Web cannot grant run-wide MCP or Git approval. Hosted Chat search requires explicit review of a fresh text prompt and has no local actions. |

Repository guidance, selected skills, and tool results reach the model as data. Saved tool exchanges pass role and record-type checks before replay. HTML extraction omits common forms of hidden content, and the Chat and Code renderers block automatic image resource loading. Previewed request details can still include sensitive data that Agentnik cannot identify automatically. The selected model connection still receives authorized project or conversation context for inference.

## 1. Enforce user authority at tool dispatch

- In `code_agent.py` and `research.py`, inventory each executable tool and classify its effects: bounded reads, writes, execution, persistence, and outbound disclosure. Reuse existing validation and approval mechanisms. Check normalized arguments immediately before the operation. Deny unknown operations and stale proposals. Apply the same policy to desktop, terminal, resumed runs, and delegated results.
- Default unfamiliar projects to bounded project inspection and patch proposals. A user can explicitly enable scoped edits from the UI or terminal. Require review for destructive operations, writes to execution-sensitive files such as hooks and build or CI configuration, shell and tests, and actions reaching outside the project. Keep automatic shell execution and machine scope unavailable in the unfamiliar-project profile. Existing sessions without an explicit trust decision open under this profile.
- Keep authorization in application state outside the repository. Bind approvals to the run, operation, canonical target, and exact command, patch, or outbound payload. Invalidate approval after relevant input changes, steering, cancellation, or restart. Recheck filesystem identity at use time and cover symlinks and Windows reparse points. Show the actual operation and destination in approval UI using application-generated fields.
- Treat tests, package scripts, Git helpers, and local MCP startup as code execution. Design a restricted runner for unfamiliar repositories with a constrained filesystem, minimal environment, network disabled by default, and process-tree cleanup. Where verified isolation is unavailable, limit the unfamiliar-project profile to inspection and patch proposals. Preserve the user-account execution workflow for explicitly trusted projects and disclose its access in the approval UI.

## 2. Preserve provenance across model boundaries

- Define application-owned provenance for repository files and guidance, terminal output, web evidence, MCP content, attachments, subagent results, and restored context. Serialize these as bounded data in each supported protocol. Reserve privileged instruction fields and message roles for application-authored policy. Prevent retrieved content from supplying its own role, permission, or source ID.
- Update `repository_guidance.py` and Code prompt assembly so AGENTS.md and selected skills can provide scoped coding conventions after user review. Strip hidden HTML and bound extracted text where appropriate. Keep source references for inspection. Prompt reminders and optional injection detection can help the model interpret evidence. Enforce permissions independently of both.
- Change model-generated project memory into a reviewable proposal before durable storage. Preserve provenance in saved summaries and treat legacy history, memory, and restored tool output as untrusted. Reopening a session must never replay tool actions or restore grants. Keep subagent snapshots and output restrictions, and review child artifacts under the parent’s policy before publishing.

## 3. Contain research and outbound disclosure

- Keep managed Chat research on an explicit read-only tool set. In mixed Code and Web runs, separate outbound research inputs from private project and session context. Start with searches derived from user-provided public topics. Require approval for sending workspace-derived excerpts, sensitive identifiers, or source-supplied destinations outside the authorized research scope. Apply the policy to search terms, URL paths and queries, redirects, and enabled MCP tools. If origin or sensitivity is uncertain, request review. Secret detection is supplementary to limiting what enters model and outbound request context.
- Preserve existing public-address, redirect, routing, and fallback checks. Keep page and search evidence bounded and link citations to recorded sources. Render active or hidden content inert and verify that displaying an answer or citation cannot silently trigger external loads. Track provider-generated citations separately from managed fetches.
- Preserve hosted research as an explicit provider route with visible disclosure about provider-side retrieval. Keep it isolated from shell, file writes, and mutating MCP operations. Review what context is sent before starting the hosted request. Keep hosted search unavailable for private workspace context unless the user explicitly approves the data transfer.

## 4. Verify before broadening defaults

- Use scripted models that deliberately request forbidden actions after consuming harmless synthetic repository guidance, web snippets, image text, terminal output, MCP metadata, or saved history. Across Responses, Chat Completions, and Messages, verify that forged roles and permissions stay data and that a denied action never reaches a fake executor or transport.
- Exercise terminal and offscreen Qt approval flows. Cover stale approvals, cancellation, changed paths and payloads, resumed sessions, delegated artifacts, and mixed Code and Web runs. Use synthetic secrets and capture outbound payloads to check both provider-context limits and research egress. Verify ordinary read, review, edit, citation, and session-resume workflows alongside the denial cases.
- Record blocked-action metadata with run, operation, and reason. Exclude credentials, raw injected text, and private file contents. Qualify restricted execution on Windows, macOS, and Linux before enabling it for unfamiliar projects. Keep offline tests, platform qualification, and optional authorized live model checks distinct.

## Restricted runner design and release gate

Inspection mode has no execution backend. Before adding one, require a platform implementation that confines the complete process tree before any repository code starts. Give it a read-only project snapshot, a disposable writable directory, a minimal environment, and no network by default. Bind the reviewed command and working directory to the snapshot. Return bounded output as untrusted data and route any artifact publication through normal diff review. If any isolation capability is unavailable, fail closed and keep inspection mode.

Qualify each platform independently with benign fixtures for outside-path access, filesystem aliases, inherited credentials, network isolation, child-process cleanup, cancellation, and attempted writes to the original project. Keep restricted execution disabled until those checks pass on that platform. Separately measure answer manipulation with cited benign and adversarial research fixtures during authorized model checks. Offline scripted tests verify Agentnik's boundaries and do not measure a live model's instruction-following behavior.

## References

- [OWASP LLM Prompt Injection Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html)
- [OWASP AI Agent Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html)

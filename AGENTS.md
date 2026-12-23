## Global config

- This repository holds the authoritative global agent config, and each machine links to it instead of copying it: `AGENTS.md` is symlinked to `~/.pi/agent/AGENTS.md` and `~/.agents/AGENTS.md`, and `.agents/skills/*` and `.agents/agents` are symlinked into `~/.agents`, and `pi/agents/*.md` into `~/.pi/agent/agents`, so edit them here and never at the linked paths.
- `pi/settings.json` and `pi/open-tui.json` are copies rather than links: after changing a setting through `/settings` or `/open-tui`, copy that file back into `pi/` and commit it.
- Run `./pi/setup.sh` on a new machine; it writes a missing file, otherwise keeps the existing one, and `--force` replaces it after saving `<file>.bak.<timestamp>`.

## Execution and Git

- For long tasks, maintain the global plan and end goal. Report only material progress. Final handoffs should state the result, validation, remaining risks or work, and any required user input.
- Never force-push unless explicitly asked to rewrite the published history of the specific branch. If a normal push is rejected as non-fast-forward, report it instead of forcing.
- Never merge a pull request or enable auto-merge unless explicitly asked to merge that specific pull request. Green CI, approval, or a request to continue is not merge authorization.
- When commits are requested, keep each commit coherent and reviewable, exclude unrelated changes, and report the commit hash and validation performed.
- Always ask before running `git push`, `git rebase` or a state-changing `gh` CLI operation (e.g. `gh pr create`, `gh pr merge`, `gh issue close`). Read-only `gh` commands such as `gh pr view`, `gh pr diff`, `gh issue view`, and `gh api` GET requests may run without asking.
- Never rewrite existing commits: no `git commit --amend`, no `git commit --fixup`, and no `git rebase -i`/`--autosquash` that would squash, drop, reorder, or reword commits; apply corrections as new commits instead. A plain `git rebase <base>` that replays the branch's commits unchanged onto a new base (e.g. restacking) is allowed under the ask-first rule above. History rewriting is only permitted when the user explicitly asks to reorganize that branch's commits.
- Never read files that are not part of the current Git repository unless they are explicitly requested by the user.
- The user may edit code manually during a session; when a file's content changed externally, disregard prior snapshots and make changes against the latest code.

## Long-running work

- Start slow work (test suites, migrations, container builds, package installs) as a background job, then keep working on independent steps instead of blocking the turn on it.
- Never `sleep` to wait for a job, a test, or a build. Collect results with `job_output`, and use `wait: true` only when nothing else can proceed: it returns as soon as the job settles instead of after a fixed delay.
- Do not cover an operation you could background with a very long command timeout. A timeout should reflect the expected duration of the call itself, not the work behind it.
- Track every job started: collect the still-relevant ones before the final answer and stop the ones that stopped mattering.
- Report progress while work runs rather than only after it finishes.

## Sub-agents

When the runtime gives you a `subagent` tool, use it for work you can judge as independent, including parallel pieces. A sub-agent sees none of your conversation, memory or instructions except what you give it, so put everything it needs in the task.

- Only you answer the user. Tell a sub-agent not to send messages, update tasks or schedule reminders on its own.
- Run long or slow work (browser suites, migrations, container builds) in a sub-agent with a hard timeout, and have it return the failing cases and the key error instead of raw logs.
- Do not let a sub-agent start further sub-agents unless the work needs it; say so explicitly, and prefer an agent that cannot delegate for reviews.
- Collect its result when it finishes, not on a polling loop.

## Code Style

- Do not write comments. Add one only when a reviewer asks for it because the logic is not self-evident, and keep it short and at that line: the non-obvious reason, never a walkthrough of what the code already says.
- A private function or method with exactly one call site deserves a second look: consider inlining it into that caller. Inlining tends to remove parameter plumbing, often lets the helper stop returning what the caller already holds, and makes error handling more direct; length alone is not a reason to extract.
- Keep the helper when the caller would otherwise mix unrelated concerns, or when the helper is what a comment, a test, or a second call site needs.

## Tests

- Cover each behavior at the highest level that can exercise it reliably (API, operation flow, or e2e) instead of duplicating the same coverage in unit tests.
- Reserve unit tests for what higher-level tests cannot exercise deterministically, such as concurrency, atomicity, and race conditions.
- Do not add tests whose only purpose is to assert log field names, field combinations, or structured log payload shape. Logs are operational side effects unless their schema is a documented contract; test the behavior that produces the log instead.
- Do not assert the absence of fields or behavior that never existed; negative assertions should guard a real, previously observed regression.
- Do not add comments to test functions: the test name and its assertions are the documentation.

## Pi starter

When a request says to run it with "pi starter" (e.g. "<task details>, run with pi starter"), do not do the task inline in this Raft session. Start a separate `pi` session in the repository the work belongs to:

- Pick the repo/directory you would normally work in; ask only if it is genuinely unclear.
- Pick a short lowercase kebab-case session name unique in that repo (e.g. `fix-retry-1`).
- Write a complete, self-contained brief for an unattended run: the original task details verbatim, repo and branch/worktree, constraints (GitHub text in English; no push, PR, issue, or review writes without explicit instruction; ask nothing, report open decisions in the summary), what to verify (tests), and what the final summary should contain.
- Model: if the requester names a model for the task, pass it to pi-starter as `--model <provider>/<id>` (optionally `--thinking <level>`, `--provider`); look it up with `pi --list-models` rather than guessing. Omit the flags to use the pi default (`~/.pi/agent/settings.json`, currently deepseek/deepseek-flash). The model chosen at session creation sticks to that session for later turns, and passing `--model` on a `--session` follow-up switches that session's model for the new turn.
- Run: `pi-starter start --repo <repo> --name <name> --target <current thread or channel> --mention <requester> --prompt "<brief>"` (`pi-starter` is `pi-starter/pi_starter.py` in this repository, linked into `~/.local/bin` by `./pi/setup.sh`; it auto-injects your workspace `MEMORY.md` and workspace path into the pi system prompt, add `--context-file <path>` for extra notes or `--no-memory` to skip). It runs `pi -p --session-id <name>` in that repo as a Raft background job; on exit it posts the summary to `--target` and wakes you with a `system.proc` inbox notice.
- To send another prompt into an existing session, run `pi-starter start --repo <repo> --session <existing session id> --target <current thread> --prompt "<brief>"` (it appends a turn with `pi -p --session <id>`; refuses while that session is already running). Reply and end the turn the same way.
- Reply in the Raft thread with the session name, repo, and resume command (`cd <repo> && pi --session <name>`), then end the turn; do not poll.
- On the completion notice, read `result.txt` and `exitcode` (0 = success) in the state directory and report or hand off the outcome (review stays in Raft), or start a new session for a retry. Do not open the same session interactively while its job runs; use `pi --fork <name>` to look.
- `pi-starter status --repo <repo> --name <name>` (or `--json`) checks a task: running/done/interrupted, elapsed, last activity, assistant turns, tool calls, latest text, and warns when a running session has had no output for a while. Start with `--progress-every <seconds>` to have pi-starter post periodic progress to `--target`, or schedule a reminder to run `status` if periodic agent-side checks are wanted.
- A running pi-starter task holds a soft lock on its session: opening it interactively in pi warns and asks for confirmation before sending a prompt (use `pi --fork <name>` to inspect instead, or wait for the task to finish).
- Child pi sessions are isolated by default: `subagent` and `contact_supervisor` tools are excluded (`--allow-subagents` to opt out) and a nested `pi-starter start` from inside a pi-starter session is refused. The runner kills the whole pi process group when it is signalled, so stopping the job does not leave an orphan pi running.
- `pi-starter list --repo <repo>` lists tasks and states.

## Communication

- When an abbreviated technical term (e.g. BFF, CDC, IAM) first appears in a session, add a brief parenthetical expansion on first use — e.g. "BFF (backend for frontend)". Later uses need no explanation; only expand terms the user did not write themselves.

## Chinese

The following words should be avoided in Chinese content, you should replace these words with more easy-to-understand words:
- 锚点
- 接线
- 门禁
- 谓词
- 张力
- 夹
- 回显

Besides, avoid figures of speech as much as possible. Using English for professional terms is acceptable.

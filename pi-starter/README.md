# pi-starter

Launch a named local `pi` session asynchronously in a repository, then notify people in Raft and the launching agent when it finishes. The session is an ordinary pi session and can be resumed in a terminal.

## Prerequisites

- Run inside a managed agent environment (with a `raft` CLI identity and `raft proc` available).
- `pi` is on PATH.

## Usage

```bash
pi-starter start \
  --repo ~/github.com/tyranitar-mega/platform \
  --name fix-retry-1 \
  --target "#onboarding-owner:94daf0a2" \
  --mention yunze-xu \
  --prompt "Implement yyy on branch xxx, run the tests, and summarize the changes"
```

- `--repo`: working directory where pi runs. In a regular repository the session is stored under that directory's pi session directory; if `--repo` is a git worktree (`.git` is a file), pi sessions are stored under the primary worktree's session directory (`~/.pi/agent/sessions/--<primary worktree path>--/`) so the session can still be found and resumed from the original project directory after the worktree is removed.
- `--session-dir <dir>` (optional): explicitly set the pi session storage/lookup directory (passed to `pi --session-dir`), overriding the automatic rule above.
- `--name`: name for the new session, also used as `--session-id` and task name. Do not reuse a name in the same repository while an old task is still present; with `--session` it names this task, and when omitted it generates `<session>-t2`, `-t3`, ...
- `--session <existing session id>`: do not create a new session; append a prompt turn to an existing pi session in that repository (`pi -p --session <id>`). Refuses to start while the same session is already running; wait for it to finish first.
- `--prompt` / `--prompt-file`: task content.
- `--target` (optional): Raft conversation to send the completion message to, such as `#channel:threadid`, `#channel`, or `dm:@name`.
- `--mention` (optional, repeatable): Raft handle to mention in the completion message.
- `--provider` / `--model` / `--thinking` (optional): passed through to `pi`; omit to use the `~/.pi/agent` defaults.
- `--context-file <path>` (optional, repeatable): inject an extra context file (such as notes) into pi's system prompt.
- `--progress-every <seconds>` (optional, disabled by default with 0): while running, send a progress message to `--target` at this interval (elapsed time, last activity, latest tool, latest reply excerpt). Without `--target` it only updates the status file and sends nothing.
- `--allow-subagents` (optional): allow the child pi to use derived tools such as `subagent` and `contact_supervisor`. Disabled by default (`--exclude-tools subagent,contact_supervisor`), and a nested `pi-starter start` from inside the child environment is refused to prevent recursion.
- By default, injects the launching agent workspace's `MEMORY.md` (from `SLOCK_CURRENT_WORKSPACE_PATH`) and the workspace path (so `notes/` is readable) into pi's system prompt; `--no-memory` disables this. The injected content is written to `context.md` in the state directory.

Other commands:

```bash
# Append a prompt turn to an existing session (same session file and context)
pi-starter start --repo <repo> --session <session-name> --target "#channel:thread-id" --prompt "Continue with xxx"

pi-starter list [--repo <path>]   # list tasks and states (pending / running / done (exit N))
pi-starter status --repo <path> --name <name> [--json] [--stale-seconds 600]
```

`status` shows the current state (pending / running / interrupted / done), elapsed time, last activity time, completed assistant turns and tool calls, latest tool, and latest reply excerpt, with `result.txt` attached once done. While running, if there is no new output for longer than `--stale-seconds`, it prints a WARNING that the session may be stuck; `--json` outputs machine-readable fields.

## Inspecting / resuming this session in a terminal

```bash
cd <repo>
pi --session <name>          # open directly by name (partial id supported)
pi -r                        # or pick the named session from the list
```

Do not open the same session in an interactive pi while its `pi -p` process is still running (two processes writing the same file will conflict); to watch it live, copy it with `pi --fork <name>`.

A running task writes a lock at `.pi-starter-locks/<session-id>.json` in the session directory (removed when pi-starter finishes). The accompanying pi extension `pi_starter_lock_extension.ts` warns when opening a locked session and asks for confirmation before sending a prompt (cancelling discards the input, confirming continues); stale locks are cleaned up automatically once none of the locked processes exist. This repository's `./pi/setup.sh` links it to `~/.pi/agent/extensions/pi-starter-lock.ts` and links `pi_starter.py` as `~/.local/bin/pi-starter`.

## How it works

- `start` writes a state directory `<state-root>/<repo-name>-<hash>/<name>/` (default `~/.local/state/raft-pi-starter/`, overridable with `RAFT_PI_STARTER_STATE`) containing `prompt.txt` and `meta.json`, then hands the run to a `raft proc start --restart on-failure:1` background job (task name `pi-<name>`, survives across turns, inspect with `raft proc logs <task name>`).
- While running, the task refreshes `status.json` in the state directory every ~5 seconds (and writes `pid`); `status` reads it directly along with the live `pi.jsonl`.
- The background job strips inherited `PI_*` session/model variables and runs `pi -p --mode json --session-id <name> -n <name> [--session-dir <dir>]`; the session file is stored at `~/.pi/agent/sessions/<dir>/<timestamp>_<name>.jsonl` (worktrees default to the primary worktree's directory).
- After pi exits, the task parses the last assistant reply and model/tool call information from `pi.jsonl`, writes `result.txt`, sends the completion message with `raft message send` when `--target` is set (the background job's `raft` can still send when the agent is offline), then intentionally exits non-zero.
- Notification mechanism: a normal exit of `raft proc` does not notify the agent; only exhausting `--restart` retries sends an `app:system.proc` Inbox notification and wakes the agent. This is used deliberately: the first exit triggers one restart, the restart sees the `done` marker and exits again immediately, and the Computer emits the Inbox notification to wake the agent. The notice reads `exited (code 1) after 1 restart`; when you see it, trust `exitcode` / `result.txt` in the state directory (exit 0 means success).
- If the pi process is killed while running (has `started` but no `done`), the restart records an "interrupted" result and notifies as usual without rerunning the task.
- Orphan prevention: pi starts in its own process group; when the runner receives SIGTERM/SIGINT/SIGHUP or exits abnormally, it terminates the whole pi process group before exiting, leaving no pi process behind.

## Cleanup

State directories are kept after a task finishes for inspecting logs and avoiding name collisions. To remove one:

```bash
rm -rf ~/.local/state/raft-pi-starter/<repo-name>-<hash>/<name>
```

#!/usr/bin/env python3
"""Start a named pi session in a repository as a Raft background job and report when it finishes."""

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

PROC_NAME_MAX = 40
SUMMARY_LIMIT = 3000
CHILD_ENV = "RAFT_PI_STARTER_CHILD"
CHILD_EXCLUDED_TOOLS = "subagent,contact_supervisor"
STRIP_ENV = (
    "PI_SESSION_ID",
    "PI_SESSION_FILE",
    "PI_SESSION_DIR",
    "PI_CODING_AGENT_SESSION_DIR",
    "PI_CODING_AGENT_DIR",
    "PI_CODING_AGENT",
    "PI_MODEL",
    "PI_PROVIDER",
    "PI_REASONING_LEVEL",
    "PI_OFFLINE",
    "PI_SKIP_VERSION_CHECK",
)


def state_root() -> Path:
    default = Path.home() / ".local" / "state" / "raft-pi-starter"
    return Path(os.environ.get("RAFT_PI_STARTER_STATE") or default).expanduser()


def normalize_repo(path: str) -> Path:
    return Path(os.path.abspath(os.path.expanduser(path)))


def repo_key(repo: Path) -> str:
    digest = hashlib.sha1(str(repo).encode()).hexdigest()[:8]
    return f"{repo.name}-{digest}"


def task_dir(repo: Path, name: str) -> Path:
    return state_root() / repo_key(repo) / name


def proc_name_for(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", ascii_name).strip("-")
    if not cleaned:
        cleaned = "task-" + hashlib.sha1(name.encode()).hexdigest()[:6]
    proc = f"pi-{cleaned}"
    if len(proc) > PROC_NAME_MAX:
        proc = proc[: PROC_NAME_MAX - 7].rstrip("-") + "-" + hashlib.sha1(name.encode()).hexdigest()[:6]
    return proc


def validate_session_name(name: str) -> str:
    name = name.strip()
    if not name or "/" in name or "\\" in name or name in (".", "..") or name.startswith("-"):
        sys.exit(f"invalid session name: {name!r}")
    if any(c.isspace() or ord(c) < 32 for c in name):
        sys.exit(f"session name must not contain spaces or control characters: {name!r}")
    return name


def strip_pi_env(env: dict) -> dict:
    out = dict(env)
    for key in STRIP_ENV:
        out.pop(key, None)
    return out


def primary_worktree_for(repo: Path) -> Path | None:
    marker = repo / ".git"
    if not marker.is_file():
        return None
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    common = Path(out)
    if not common.is_absolute():
        common = (repo / common).resolve()
    if common.name == ".git":
        primary = common.parent
        if primary != repo.resolve() and primary.is_dir():
            return primary
    return None


def default_pi_session_dir(cwd: Path) -> Path:
    resolved = str(Path(os.path.abspath(str(cwd))).resolve())
    encoded = re.sub(r"[/\\:]", "-", resolved.lstrip("/\\"))
    return Path(os.environ.get("PI_CODING_AGENT_DIR", str(Path.home() / ".pi" / "agent"))).expanduser() / "sessions" / f"--{encoded}--"


def resolve_session_dir(repo: Path, explicit: str | None) -> tuple[Path | None, Path]:
    if explicit:
        return Path(explicit).expanduser().resolve(), repo
    primary = primary_worktree_for(repo)
    if primary is not None:
        return default_pi_session_dir(primary), primary
    return None, repo


def resume_hint(meta: dict) -> str:
    session_id = meta["session_id"]
    session_dir = meta.get("session_dir")
    if session_dir:
        resume_repo = meta.get("resume_repo") or meta["repo"]
        if meta.get("resume_repo"):
            return f"cd {resume_repo} && pi --session {session_id}"
        return f"cd {meta['repo']} && pi --session {session_id} --session-dir {session_dir}"
    return f"cd {meta['repo']} && pi --session {session_id}"


def build_pi_command(args, prompt: str, context_file) -> list:
    if getattr(args, "resume_session", False):
        cmd = ["pi", "-p", "--mode", "json", "--session", args.session_id]
    else:
        cmd = ["pi", "-p", "--mode", "json", "--session-id", args.session_id, "-n", args.name]
    if getattr(args, "session_dir", None):
        cmd += ["--session-dir", args.session_dir]
    if context_file:
        cmd += ["--append-system-prompt", str(context_file)]
    if args.provider:
        cmd += ["--provider", args.provider]
    if args.model:
        cmd += ["--model", args.model]
    if args.thinking:
        cmd += ["--thinking", args.thinking]
    if not getattr(args, "allow_subagents", False):
        cmd += ["--exclude-tools", CHILD_EXCLUDED_TOOLS]
    cmd += ["--", prompt]
    return cmd


def parse_session_output(jsonl_path: Path) -> dict:
    final_text = ""
    model = None
    provider = None
    usage = None
    tool_calls = 0
    errors = []
    if not jsonl_path.exists():
        return {"text": final_text, "model": model, "provider": provider, "usage": usage, "tool_calls": 0, "errors": errors}
    with jsonl_path.open("r", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = event.get("type")
            if kind == "turn_end":
                msg = event.get("message") or {}
                if msg.get("role") != "assistant":
                    continue
                texts = [part.get("text", "") for part in msg.get("content") or [] if isinstance(part, dict) and part.get("type") == "text"]
                if texts:
                    final_text = "\n".join(t for t in texts if t).strip()
                for part in msg.get("content") or []:
                    if isinstance(part, dict) and part.get("type") == "toolCall":
                        tool_calls += 1
                model = msg.get("model") or model
                provider = msg.get("provider") or provider
                usage = msg.get("usage") or usage
                stop_reason = msg.get("stopReason")
                if stop_reason and stop_reason not in ("stop", "toolUse"):
                    errors.append(f"assistant stopReason={stop_reason}")
            elif kind == "agent_end":
                aborted = event.get("aborted")
                if aborted:
                    errors.append("agent aborted")
    return {"text": final_text, "model": model, "provider": provider, "usage": usage, "tool_calls": tool_calls, "errors": errors}


def filter_stderr(text: str) -> str:
    lines = [line for line in text.splitlines() if not line.startswith("Warning: No project session found with id")]
    return "\n".join(lines)


def truncate(text: str, limit: int = SUMMARY_LIMIT) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    head = text[: limit * 2 // 3].rstrip()
    tail = text[-limit // 3 :].lstrip()
    return f"{head}\n... ({len(text) - len(head) - len(tail)} characters omitted in the middle) ...\n{tail}"


def scan_progress(jsonl_path: Path) -> dict:
    info = {
        "events": 0,
        "turns": 0,
        "tool_calls": 0,
        "last_event": None,
        "last_tool": None,
        "text": "",
        "last_activity": None,
    }
    if not jsonl_path.exists():
        return info
    try:
        info["last_activity"] = jsonl_path.stat().st_mtime
    except OSError:
        pass
    try:
        with jsonl_path.open("r", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                info["events"] += 1
                kind = event.get("type")
                info["last_event"] = kind
                if kind == "tool_execution_start":
                    args = event.get("args")
                    preview = json.dumps(args, ensure_ascii=False) if args is not None else ""
                    info["last_tool"] = {"name": event.get("toolName"), "args": preview[:120]}
                elif kind == "tool_execution_end":
                    info["tool_calls"] += 1
                elif kind == "turn_end":
                    msg = event.get("message") or {}
                    if msg.get("role") == "assistant":
                        info["turns"] += 1
                        texts = [part.get("text", "") for part in msg.get("content") or [] if isinstance(part, dict) and part.get("type") == "text"]
                        if texts:
                            joined = "\n".join(t for t in texts if t).strip()
                            if joined:
                                info["text"] = joined
    except OSError:
        pass
    return info


def iso_local(ts) -> str:
    if not ts:
        return "?"
    return time.strftime("%Y-%m-%d %H:%M:%S %z", time.localtime(ts))


def human_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"


def process_alive(task: Path) -> bool:
    pid_file = task / "pid"
    if not pid_file.exists():
        return False
    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, 0)
        return True
    except (ValueError, ProcessLookupError, PermissionError, OSError):
        return False


def collect_status(task: Path) -> dict:
    meta = json.loads((task / "meta.json").read_text())
    progress = scan_progress(task / "pi.jsonl")
    now = time.time()
    started = (task / "started").exists()
    done = (task / "done").exists()
    exit_code = None
    if done and (task / "exitcode").exists():
        exit_code = (task / "exitcode").read_text().strip()
    if done:
        state = "done"
    elif started:
        state = "running" if process_alive(task) else "interrupted"
    else:
        state = "pending"
    started_at = None
    if (task / "started").exists():
        try:
            started_at = float((task / "started").read_text().strip())
        except ValueError:
            started_at = None
    finished_at = None
    if (task / "done").exists():
        try:
            finished_at = float((task / "done").read_text().strip())
        except ValueError:
            finished_at = None
    last_activity = progress.get("last_activity")
    return {
        "name": meta["name"],
        "repo": meta["repo"],
        "session_id": meta.get("session_id", meta["name"]),
        "state": state,
        "exit_code": exit_code,
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_seconds": int((finished_at or now) - started_at) if started_at else None,
        "last_activity": last_activity,
        "idle_seconds": int(now - last_activity) if last_activity else None,
        "events": progress["events"],
        "turns": progress["turns"],
        "tool_calls": progress["tool_calls"],
        "last_event": progress["last_event"],
        "last_tool": progress["last_tool"],
        "last_text": progress["text"][-1000:],
        "target": meta.get("target"),
        "state_dir": str(task),
    }


def write_status(task: Path) -> None:
    try:
        data = collect_status(task)
        tmp = task / "status.json.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        tmp.replace(task / "status.json")
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"status write failed: {exc}\n")


def format_status(st: dict, stale_seconds: int = 600) -> str:
    lines = [
        f"session: {st['name']}",
        f"repo: {st['repo']}",
        f"state: {st['state']}",
    ]
    if st["state"] == "done":
        lines.append(f"exit code: {st['exit_code']}")
    if st["elapsed_seconds"] is not None:
        lines.append(f"elapsed: {human_duration(st['elapsed_seconds'])}")
    if st["last_activity"]:
        didle = st["idle_seconds"]
        note = f" (no new output for {human_duration(didle)})" if st["state"] == "running" and didle is not None and didle >= 10 else ""
        lines.append(f"last activity: {human_duration(didle)} ago ({iso_local(st['last_activity'])}){note}")
    else:
        lines.append("last activity: none yet")
    lines.append(f"progress: {st['turns']} assistant turns, {st['tool_calls']} tool calls, {st['events']} events, last event: {st['last_event']}")
    if st["last_tool"]:
        lines.append(f"last tool: {st['last_tool']['name']} {st['last_tool']['args']}")
    if st["state"] == "running" and st["idle_seconds"] is not None and st["idle_seconds"] > stale_seconds:
        lines.append(f"WARNING: no output for {human_duration(st['idle_seconds'])} (stale threshold {stale_seconds}s); session may be stuck")
    if st["state"] == "interrupted":
        lines.append("WARNING: task process is gone but the session is not marked done; it will be finalized on the next restart or must be cleaned up")
    if st["last_text"]:
        lines.append("")
        lines.append("latest assistant text:")
        lines.append(truncate(st["last_text"], 800))
    lines.append("")
    lines.append(f"state dir: {st['state_dir']}")
    result = Path(st["state_dir"]) / "result.txt"
    if st["state"] == "done" and result.exists():
        lines.append("")
        lines.append(result.read_text().strip())
    return "\n".join(lines)


def compose_progress_message(meta: dict, st: dict) -> str:
    parts = []
    label = st["session_id"] if st["session_id"] == st["name"] else f"{st['session_id']} (task {st['name']})"
    parts.append(f"⏳ pi session \"{label}\" is still running ({human_duration(st['elapsed_seconds'] or 0)} elapsed).")
    if st["idle_seconds"] is not None:
        parts.append(f"Last activity {human_duration(st['idle_seconds'])} ago, event {st['last_event']}.")
    parts.append(f"Completed {st['turns']} assistant turns and {st['tool_calls']} tool calls.")
    if st["last_tool"]:
        parts.append(f"Last tool: {st['last_tool']['name']} {st['last_tool']['args']}")
    if st["last_text"]:
        parts.append("Latest reply excerpt: " + truncate(st["last_text"], 400))
    return " ".join(parts)


def compose_message(meta: dict, exit_code, parsed: dict, stderr_tail: str, interrupted: bool) -> str:
    name = meta["name"]
    repo = meta["repo"]
    session_id = meta["session_id"]
    lines = []
    mentions = meta.get("mentions") or []
    if mentions:
        lines.append(" ".join(f"@{m.lstrip('@')}" for m in mentions))
        lines.append("")
    label = session_id if session_id == name else f"{session_id} (task {name})"
    if interrupted:
        lines.append(f"pi session \"{label}\" was interrupted (the task process exited before pi finished). Repo: `{repo}`")
    elif exit_code == 0:
        lines.append(f"pi session \"{label}\" completed (exit 0). Repo: `{repo}`")
    else:
        lines.append(f"pi session \"{label}\" failed (exit {exit_code}). Repo: `{repo}`")
    lines.append("")
    resume = resume_hint(meta)
    lines.append(f"Resume/inspect: `{resume}`, or run `pi -r` in that directory and pick the named session.")
    info = []
    if parsed.get("provider") or parsed.get("model"):
        info.append(f"Model `{(parsed.get('provider') or '')}/{(parsed.get('model') or '')}`")
    if parsed.get("tool_calls"):
        info.append(f"Tool calls: {parsed['tool_calls']}")
    if info:
        lines.append(", ".join(info))
    lines.append("")
    lines.append("Summary:")
    text = truncate(parsed.get("text") or "")
    if text:
        lines.append(text)
    else:
        lines.append("(no final reply was extracted; see the logs)")
    if parsed.get("errors"):
        lines.append("")
        lines.append("Notes: " + "; ".join(parsed["errors"]))
    if stderr_tail.strip():
        lines.append("")
        lines.append("stderr tail:")
        lines.append("```")
        lines.append(truncate(stderr_tail.strip(), 800))
        lines.append("```")
    lines.append("")
    lines.append(f"Logs and result: `{meta['state_dir']}` (pi.jsonl / result.txt / stderr.log)")
    return "\n".join(lines)


def send_notification(meta: dict, body: str) -> bool:
    target = meta.get("target")
    if not target:
        return False
    return send_to(target, body)


def send_to(target: str, body: str) -> bool:
    try:
        proc = subprocess.run(
            ["raft", "message", "send", "--target", target],
            input=body,
            text=True,
            capture_output=True,
            timeout=60,
        )
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"notification failed: {exc}\n")
        return False
    if proc.returncode != 0:
        sys.stderr.write(f"notification failed (exit {proc.returncode}): {proc.stdout}{proc.stderr}\n")
        return False
    return True


def session_lock_dir(session_dir: Path) -> Path:
    return session_dir / ".pi-starter-locks"


def write_session_lock(session_dir: Path, session_id: str, meta: dict, runner_pid: int, pi_pid: int | None) -> Path:
    lock_dir = session_lock_dir(session_dir)
    lock_dir.mkdir(parents=True, exist_ok=True)
    path = lock_dir / f"{session_id}.json"
    tmp = lock_dir / f"{session_id}.json.tmp"
    data = {
        "session_id": session_id,
        "name": meta.get("name"),
        "task": meta.get("name"),
        "repo": meta.get("repo"),
        "state_dir": meta.get("state_dir"),
        "runner_pid": runner_pid,
        "pi_pid": pi_pid,
        "updated_at": int(time.time()),
    }
    tmp.write_text(json.dumps(data, ensure_ascii=False) + "\n")
    tmp.replace(path)
    return path


def remove_session_lock(path: Path, runner_pid: int) -> None:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return
    if data.get("runner_pid") != runner_pid:
        return
    try:
        path.unlink()
    except OSError:
        pass


def terminate_process_group(proc: subprocess.Popen, grace: float = 5.0) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        return
    try:
        proc.wait(timeout=grace)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass


def run_job(args) -> int:
    task = Path(args.state_dir)
    meta_path = task / "meta.json"
    if not meta_path.exists():
        sys.stderr.write(f"missing meta.json in {task}\n")
        return 1
    meta = json.loads(meta_path.read_text())

    if (task / "done").exists():
        # Second run of the --restart on-failure:1 job: let it fail again so the Computer
        # exhausts the retry budget and sends the inbox notice that wakes the agent.
        return 1

    if (task / "started").exists():
        stderr_log = task / "stderr.log"
        stderr_tail = filter_stderr(stderr_log.read_text(errors="replace")[-1000:]) if stderr_log.exists() else ""
        body = compose_message(meta, "crashed", {}, stderr_tail, interrupted=True)
        (task / "result.txt").write_text(body + "\n")
        (task / "exitcode").write_text("crashed\n")
        (task / "done").write_text(str(int(time.time())) + "\n")
        write_status(task)
        send_notification(meta, body)
        return 1

    if CHILD_ENV in os.environ:
        sys.stderr.write(f"refusing to start a nested pi-starter task from inside a pi-starter session ({CHILD_ENV} is set)\n")
        return 1
    (task / "started").write_text(str(int(time.time())) + "\n")
    prompt = (task / "prompt.txt").read_text()
    context_path = task / "context.md"
    pi_cmd = build_pi_command(args, prompt, context_path if context_path.exists() else None)
    env = strip_pi_env(os.environ)
    env[CHILD_ENV] = "1"

    jsonl_out = task / "pi.jsonl"
    stderr_log = task / "stderr.log"
    exit_code = None
    progress_every = meta.get("progress_every") or 0
    child = {"proc": None}
    session_dir = Path(args.session_dir) if getattr(args, "session_dir", None) else (
        Path(meta["session_dir"]) if meta.get("session_dir") else default_pi_session_dir(Path(args.repo))
    )
    lock_path = Path(write_session_lock(session_dir, meta.get("session_id", args.session_id), meta, os.getpid(), None))

    def handle_signal(signum, _frame):
        proc = child["proc"]
        if proc is not None:
            terminate_process_group(proc)
        raise SystemExit(128 + signum)

    old_handlers = {}
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            old_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, handle_signal)
        except (ValueError, OSError):
            pass
    try:
        try:
            with jsonl_out.open("w") as out_fh, stderr_log.open("w") as err_fh:
                proc = subprocess.Popen(pi_cmd, cwd=args.repo, env=env, stdout=out_fh, stderr=err_fh, start_new_session=True)
                child["proc"] = proc
                (task / "pid").write_text(str(proc.pid) + "\n")
                write_session_lock(session_dir, meta.get("session_id", args.session_id), meta, os.getpid(), proc.pid)
                write_status(task)
                last_status = time.time()
                last_progress = time.time()
                while proc.poll() is None:
                    now = time.time()
                    if now - last_status >= 5:
                        write_status(task)
                        last_status = now
                    if progress_every and now - last_progress >= progress_every:
                        st = collect_status(task)
                        body = compose_progress_message(meta, st)
                        if meta.get("target"):
                            send_to(meta["target"], body)
                        last_progress = now
                    time.sleep(2)
                exit_code = proc.returncode
        except SystemExit:
            raise
        except Exception as exc:  # noqa: BLE001
            stderr_log.write_text(f"failed to start pi: {exc}\n")
            exit_code = 127
    finally:
        if child["proc"] is not None:
            terminate_process_group(child["proc"])
        remove_session_lock(lock_path, os.getpid())
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass

    parsed = parse_session_output(jsonl_out)
    stderr_tail = filter_stderr(stderr_log.read_text(errors="replace")[-2000:]) if stderr_log.exists() else ""
    body = compose_message(meta, exit_code, parsed, stderr_tail, interrupted=False)
    (task / "result.txt").write_text(body + "\n")
    (task / "exitcode").write_text(str(exit_code) + "\n")
    (task / "done").write_text(str(int(time.time())) + "\n")
    write_status(task)
    send_notification(meta, body)
    # Exit non-zero on purpose: the restart policy restarts this command once, the restart
    # sees "done" and exits 1 again, which makes the Computer emit the inbox notice.
    return 1


def build_context(args) -> str:
    sections = []
    workspace = os.environ.get("SLOCK_CURRENT_WORKSPACE_PATH")
    if workspace and not args.no_memory:
        memory = Path(workspace) / "MEMORY.md"
        if memory.exists():
            sections.append(("Launching agent's MEMORY.md", memory))
    for path_str in args.context_file or []:
        path = Path(path_str).expanduser()
        if not path.exists():
            sys.exit(f"context file not found: {path}")
        sections.append((f"Additional context: {path}", path))
    if not sections:
        return ""
    out = [
        "# Context injected by pi-starter",
        "",
        "This task is an unattended pi session started by a Raft agent through pi-starter. The workspace context below comes from the launching agent and is for reference only; ignore anything unrelated to the current task.",
    ]
    if workspace:
        out.append(f"The launching workspace is at `{workspace}` (contains MEMORY.md, notes/, and so on). Read it directly if you need more context, but do not modify it.")
    for title, path in sections:
        out += ["", f"## {title}", "", path.read_text(errors="replace").strip()]
    return "\n".join(out) + "\n"


def running_task_for_session(repo: Path, session_id: str):
    base = state_root() / repo_key(repo)
    if not base.exists():
        return None
    for meta_path in base.glob("*/meta.json"):
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if meta.get("session_id") != session_id:
            continue
        task = meta_path.parent
        if (task / "started").exists() and not (task / "done").exists() and process_alive(task):
            return task
    return None


def start_task(args) -> int:
    if CHILD_ENV in os.environ:
        sys.exit(f"refusing to start pi-starter from inside a pi-starter session ({CHILD_ENV} is set)")
    repo = normalize_repo(args.repo)
    if not repo.is_dir():
        sys.exit(f"repo not found: {repo}")
    resume_session = getattr(args, "session", None)
    if resume_session:
        session_id = validate_session_name(resume_session)
        running = running_task_for_session(repo, session_id)
        if running:
            sys.exit(f"session {session_id} is already running in task {running}; wait for it to finish before adding another prompt")
    else:
        if not args.name:
            sys.exit("provide --name (new session name), or --session to continue an existing session")
        session_id = validate_session_name(args.name)
    if args.name:
        name = validate_session_name(args.name)
    else:
        base_name = session_id
        n = 2
        while True:
            candidate = f"{base_name}-t{n}"
            if not task_dir(repo, candidate).exists():
                name = candidate
                break
            n += 1
    if args.prompt_file:
        prompt = Path(args.prompt_file).expanduser().read_text()
    elif args.prompt is not None:
        prompt = args.prompt
    else:
        sys.exit("provide --prompt or --prompt-file")
    if not prompt.strip():
        sys.exit("prompt is empty")

    task = task_dir(repo, name)
    if (task / "done").exists() or (task / "started").exists():
        sys.exit(f"task state already exists at {task}; choose another --name or remove that directory")
    session_dir, resume_repo = resolve_session_dir(repo, getattr(args, "session_dir", None))
    if session_dir is not None:
        session_dir.mkdir(parents=True, exist_ok=True)
    task.mkdir(parents=True, exist_ok=True)
    meta = {
        "name": name,
        "session_id": session_id,
        "resume": bool(resume_session),
        "repo": str(repo),
        "target": args.target,
        "mentions": args.mention or [],
        "state_dir": str(task),
        "progress_every": args.progress_every or 0,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if session_dir is not None:
        meta["session_dir"] = str(session_dir)
        if resume_repo.resolve() != repo.resolve():
            meta["resume_repo"] = str(resume_repo)
    (task / "prompt.txt").write_text(prompt)
    context = build_context(args)
    if context:
        (task / "context.md").write_text(context)
        meta["context_files"] = args.context_file or []
        meta["memory_injected"] = not args.no_memory
    (task / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

    proc_name = proc_name_for(name)
    run_cmd = [
        "raft",
        "proc",
        "start",
        "--name",
        proc_name,
        "--cwd",
        str(repo),
        "--restart",
        "on-failure:1",
        "--",
        sys.executable,
        str(Path(__file__).resolve()),
        "_run",
        "--state-dir",
        str(task),
        "--repo",
        str(repo),
        "--name",
        name,
        "--session-id",
        session_id,
    ]
    if resume_session:
        run_cmd += ["--resume-session"]
    if session_dir is not None:
        run_cmd += ["--session-dir", str(session_dir)]
    if args.provider:
        run_cmd += ["--provider", args.provider]
    if args.model:
        run_cmd += ["--model", args.model]
    if args.thinking:
        run_cmd += ["--thinking", args.thinking]
    if getattr(args, "allow_subagents", False):
        run_cmd += ["--allow-subagents"]

    proc = subprocess.run(run_cmd, text=True, capture_output=True)
    if proc.stdout:
        sys.stdout.write(proc.stdout)
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    if proc.returncode != 0:
        # leave no state behind when the job could not start
        shutil.rmtree(task, ignore_errors=True)
        return proc.returncode
    print(f"session id: {session_id}")
    print(f"task name:  {name}")
    print(f"state dir:  {task}")
    print(f"resume:     {resume_hint(meta)}")
    return 0


def status_task(args) -> int:
    if args.state_dir:
        task = Path(args.state_dir).expanduser()
    else:
        if not args.repo or not args.name:
            sys.exit("provide --state-dir, or both --repo and --name")
        task = task_dir(normalize_repo(args.repo), validate_session_name(args.name))
    if not (task / "meta.json").exists():
        sys.exit(f"no task at {task}")
    st = collect_status(task)
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
    else:
        print(format_status(st, stale_seconds=args.stale_seconds))
    return 0


def list_tasks(args) -> int:
    root = state_root()
    if not root.exists():
        print("no tasks")
        return 0
    repo = normalize_repo(args.repo) if args.repo else None
    base = root / repo_key(repo) if repo else root
    if not base.exists():
        print("no tasks")
        return 0
    for meta_path in sorted(base.rglob("meta.json")):
        task = meta_path.parent
        meta = json.loads(meta_path.read_text())
        if (task / "done").exists():
            code = (task / "exitcode").read_text().strip() if (task / "exitcode").exists() else "?"
            status = f"done (exit {code})"
        elif (task / "started").exists():
            status = "running"
        else:
            status = "pending"
        created = meta.get("created_at", "")
        print(f"{meta['name']}\t{status}\t{created}\t{meta['repo']}\t{task}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="start a named pi session in a repo")
    p_start.add_argument("--repo", required=True, help="repository directory where pi runs")
    p_start.add_argument("--session-dir", help="pi session storage/lookup directory (default: pi\'s dir for --repo, or the main worktree\'s pi session dir when --repo is a linked git worktree)")
    p_start.add_argument("--name", help="new task name (and new session id if --session is not given); auto-generated when --session is given")
    p_start.add_argument("--session", help="continue an existing pi session id in that repo with the given prompt")
    p_start.add_argument("--prompt", help="task prompt")
    p_start.add_argument("--prompt-file", help="read the prompt from a file")
    p_start.add_argument("--target", help="Raft conversation to post the completion message to, e.g. #channel:threadid or dm:@name")
    p_start.add_argument("--mention", action="append", help="Raft handle to @mention in the completion message (repeatable)")
    p_start.add_argument("--provider", help="pi --provider value")
    p_start.add_argument("--model", help="pi --model value, e.g. deepseek/deepseek-flash")
    p_start.add_argument("--thinking", help="pi --thinking level")
    p_start.add_argument("--context-file", action="append", help="extra context file appended to the pi system prompt (repeatable)")
    p_start.add_argument("--no-memory", action="store_true", help="do not inject the calling agent's workspace MEMORY.md")
    p_start.add_argument("--progress-every", type=int, default=0, help="post a progress update to --target every N seconds (default 0 = off; status.json is always kept fresh)")
    p_start.add_argument("--allow-subagents", action="store_true", help="allow the child pi session to use subagent tools (default: disabled to prevent nested pi sessions)")

    p_run = sub.add_parser("_run", help=argparse.SUPPRESS)
    p_run.add_argument("--state-dir", required=True)
    p_run.add_argument("--repo", required=True)
    p_run.add_argument("--name", required=True)
    p_run.add_argument("--session-id", required=True)
    p_run.add_argument("--resume-session", action="store_true")
    p_run.add_argument("--session-dir")
    p_run.add_argument("--provider")
    p_run.add_argument("--model")
    p_run.add_argument("--thinking")
    p_run.add_argument("--allow-subagents", action="store_true")

    p_status = sub.add_parser("status", help="check the current state and progress of a task")
    p_status.add_argument("--repo")
    p_status.add_argument("--name")
    p_status.add_argument("--state-dir")
    p_status.add_argument("--json", action="store_true", help="print machine-readable status")
    p_status.add_argument("--stale-seconds", type=int, default=600, help="warn when a running session has no output for this long (default 600)")

    p_list = sub.add_parser("list", help="list tasks and their state")
    p_list.add_argument("--repo", help="only tasks for this repo")

    args = parser.parse_args()
    if args.command == "start":
        return start_task(args)
    if args.command == "_run":
        return run_job(args)
    if args.command == "status":
        return status_task(args)
    if args.command == "list":
        return list_tasks(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())

import { existsSync, readFileSync, unlinkSync } from "node:fs";
import { join } from "node:path";

function isAlive(pid: number): boolean {
	if (!Number.isInteger(pid) || pid <= 0) return false;
	try {
		process.kill(pid, 0);
		return true;
	} catch (err: any) {
		return err?.code === "EPERM";
	}
}

function activeLock(ctx: any): any {
	if (process.env.RAFT_PI_STARTER_CHILD === "1") return null;
	const dir = ctx?.sessionManager?.getSessionDir?.();
	const sessionId = ctx?.sessionManager?.getSessionId?.();
	if (!dir || !sessionId) return null;
	const path = join(dir, ".pi-starter-locks", `${sessionId}.json`);
	if (!existsSync(path)) return null;
	let info: any;
	try {
		info = JSON.parse(readFileSync(path, "utf8"));
	} catch {
		return null;
	}
	if (info.pi_pid === process.pid) return null;
	const pids = [info.pi_pid, info.runner_pid].filter((p: any) => typeof p === "number");
	if (pids.length > 0 && !pids.some(isAlive)) {
		try {
			unlinkSync(path);
		} catch {
			// another process may have removed it already
		}
		return null;
	}
	return { ...info, path };
}

export default function (pi: any) {
	pi.on("session_start", (_event: any, ctx: any) => {
		const lock = activeLock(ctx);
		if (!lock || !ctx.hasUI) return;
		ctx.ui.notify(
			`pi-starter task "${lock.name}" is running in this session (pid ${lock.pi_pid ?? lock.runner_pid}). Avoid sending prompts here; use \`pi --fork\` or wait for it to finish.`,
			"warning",
		);
	});

	pi.on("input", async (_event: any, ctx: any) => {
		const lock = activeLock(ctx);
		if (!lock || !ctx.hasUI) return { action: "continue" };
		const ok = await ctx.ui.confirm(
			"Session in use by pi-starter",
			`pi-starter task "${lock.name}" is running in this session (pid ${lock.pi_pid ?? lock.runner_pid}). Sending a prompt now may conflict with the background task. Continue anyway?`,
		);
		if (ok) return { action: "continue" };
		ctx.ui.notify("Prompt cancelled: this session is locked by a running pi-starter task.", "warning");
		return { action: "handled" };
	});
}

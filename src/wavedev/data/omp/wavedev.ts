import { spawn, spawnSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import {
    closeSync, constants, fstatSync, lstatSync, openSync, readFileSync, renameSync, rmSync, writeFileSync,
} from "node:fs";
import { dirname, join } from "node:path";
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent";

type Revision = {
    launch: string;
    session: string;
    request_id: string;
    feedback: string;
    created_at_ms: number;
    expires_at_ms: number;
};

function readRevision(path: string): Revision | undefined {
    try {
        const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
        try {
            if (!fstatSync(fd).isFile()) return;
            const request = JSON.parse(readFileSync(fd, "utf8")) as Revision | null;
            if (request && typeof request.request_id === "string" && /^[a-f0-9]{32}$/.test(request.request_id) &&
                typeof request.feedback === "string" && request.feedback.trim() &&
                Number.isSafeInteger(request.created_at_ms) && Number.isSafeInteger(request.expires_at_ms))
                return request;
        } finally {
            closeSync(fd);
        }
    } catch {
        // The sender may not have published a request, or may have removed it.
    }
}

function writeReceipt(directory: string, mailbox: string, request: Revision) {
    const receipt = join(directory, `plan-revision-${request.request_id}.receipt`);
    const temporary = `${receipt}.${randomUUID()}.tmp`;
    try {
        if (!lstatSync(dirname(directory)).isDirectory() || !lstatSync(directory).isDirectory() ||
            lstatSync(receipt, {throwIfNoEntry: false})?.isSymbolicLink()) return;
        const fd = openSync(temporary, "wx", 0o600);
        try {
            try {
                writeFileSync(fd, request.request_id);
            } finally {
                closeSync(fd);
            }
            if (readRevision(mailbox)?.request_id !== request.request_id || Date.now() >= request.expires_at_ms) return;
            renameSync(temporary, receipt);
        } finally {
            rmSync(temporary, {force: true});
        }
    } catch {
        // Without proof on disk wavedev reports an uncertain delivery.
    }
}

export default function (pi: ExtensionAPI) {
    const {WAVEDEV_CHAT: chat, WAVEDEV_WAVE: wave, WAVEDEV_LAUNCH: launch} = process.env;
    if (!chat) return;
    const [command, ...prefix] = JSON.parse(process.env.WAVEDEV_ARGV!);
    function run(args: string[], input?: unknown) {
        const result = spawnSync(command, [...prefix, ...args], {
            input: JSON.stringify(input), encoding: "utf8", maxBuffer: 16 * 1024 * 1024,
        });
        if (result.error) throw result.error;
        return output(result.status, result.stdout, result.stderr);
    }
    function output(status: number | null, stdout: string, stderr: string) {
        if (status !== 0) {
            const error = stdout && JSON.parse(stdout).error;
            throw new Error(error || stderr || `wavedev exited ${status}`);
        }
        return stdout;
    }
    async function runAsync(args: string[], input: unknown) {
        const child = spawn(command, [...prefix, ...args]);
        let stdout = "", stderr = "";
        const {promise, resolve, reject} = Promise.withResolvers<number | null>();
        child.once("error", reject);
        child.once("close", resolve);
        child.stdout.setEncoding("utf8").on("data", chunk => stdout += chunk);
        child.stderr.setEncoding("utf8").on("data", chunk => stderr += chunk);
        child.stdin.once("error", reject);
        child.stdin.end(JSON.stringify(input));
        return output(await promise, stdout, stderr);
    }
    const schemas = JSON.parse(run(["tool", "--list"]));
    const names = new Set<string>();
    let main = false;
    for (const {name: tool, description, inputSchema} of schemas) {
        const name = tool === "ask" ? "wavedev_ask" : tool;
        names.add(name);
        pi.registerTool({
            name, label: name, description, parameters: pi.typebox.Type.Unsafe(inputSchema), loadMode: "essential",
            async execute(_id, args) {
                if (!main) throw new Error("Wave tools belong to the parent chat");
                const result = JSON.parse(await runAsync(["tool", tool, "--json"], args));
                if (!result.ok) throw new Error(result.error);
                return {content: [{type: "text", text: result.text}], details: {}};
            },
        });
    }

    function hook(native: string, data = {}) {
        if (main) run(["hook", "omp", native], data);
    }
    const plans = new Map<string, string>();
    let session: string;
    const directory = wave && launch ? join(wave, ".wavedev", "local", "run", chat) : undefined;
    const mailbox = directory && join(directory, "plan-revision.json");
    const consumed = new Set<string>();
    let poll: {reviewId: string; stop: () => void} | undefined;
    type Submission = {
        reviewId: string;
        request: Revision;
        cancelExpiry: () => void;
        accepted: boolean;
        resolved: boolean;
        prompted: boolean;
    };
    let submission: Submission | undefined;

    function stopPoll() {
        poll?.stop();
        poll = undefined;
    }
    function clearSubmission() {
        submission?.cancelExpiry();
        submission = undefined;
    }
    function acknowledge() {
        if (!directory || !mailbox || !submission?.accepted || !submission.resolved || !submission.prompted) return;
        const {request} = submission;
        clearSubmission();
        if (request.session === session && request.launch === process.env.WAVEDEV_LAUNCH &&
            Date.now() < request.expires_at_ms)
            writeReceipt(directory, mailbox, request);
    }

    pi.on("session_start", async (e, ctx) => {
        stopPoll();
        clearSubmission();
        main = ctx.agent.kind === "main";
        if (!main) return pi.setActiveTools(pi.getActiveTools().filter(name => !names.has(name)));
        session = ctx.sessionManager.getSessionId();
        hook(e.type, {session, transcript_path: ctx.sessionManager.getSessionFile()});
    });
    pi.on("session_switch", (e, ctx) => {
        if (!main) return;
        stopPoll();
        clearSubmission();
        const previous_session = session;
        session = ctx.sessionManager.getSessionId();
        hook(e.type, {previous_session, session, transcript_path: ctx.sessionManager.getSessionFile()});
    });
    pi.on("session_shutdown", () => {
        stopPoll();
        clearSubmission();
    });
    pi.on("input", (e, ctx) => {
        if (!main || e.source !== "interactive") return;
        // Acknowledge the submit without delaying omp or changing its input.
        void runAsync(["hook", "omp", e.type], {text: e.text}).catch(() => {
            ctx.ui.notify("Could not record wavedev prompt submission", "warning");
        });
    });
    // turn_end also fires between tool calls, when the agent isn't idle yet.
    pi.on("agent_end", e => {
        if (e.willContinue || plans.size) return;
        const message = e.messages.findLast(m => m.role === "assistant");
        const last_message = message?.content.filter(part => part.type === "text").map(part => part.text).join("\n");
        hook(e.type, {last_message});
    });
    pi.on("plan_review_requested", (e, ctx) => {
        const opened = Date.now();
        if (main && e.sessionId === session) stopPoll();
        plans.set(e.reviewId, e.planContent);
        hook(e.type, {planContent: e.planContent});
        if (!main || !mailbox || e.sessionId !== session ||
            typeof ctx.getPendingPlanReview !== "function" || typeof ctx.resolvePlanReview !== "function") return;
        const {reviewId, sessionId} = e;
        const timer = ctx.setInterval(() => {
            if (poll?.reviewId !== reviewId) return;
            const request = readRevision(mailbox);
            const now = Date.now();
            if (!request || request.launch !== launch || request.session !== sessionId ||
                request.created_at_ms < opened || request.created_at_ms > now || request.expires_at_ms <= now ||
                consumed.has(request.request_id)) return;
            const current = ctx.getPendingPlanReview();
            if (current?.reviewId !== reviewId || current.sessionId !== sessionId ||
                ctx.sessionManager.getSessionId() !== sessionId || session !== sessionId ||
                process.env.WAVEDEV_LAUNCH !== launch) {
                stopPoll();
                return;
            }
            const remaining = request.expires_at_ms - Date.now();
            if (remaining <= 0) return;
            consumed.add(request.request_id);
            clearSubmission();
            const expiry = ctx.setTimeout(() => {
                if (submission === attempt) clearSubmission();
            }, remaining);
            const attempt: Submission = {
                reviewId, request, cancelExpiry: () => ctx.clearTimer(expiry),
                accepted: false, resolved: false, prompted: false,
            };
            submission = attempt;
            // A successful resolve can emit either native event before the other.
            try {
                attempt.accepted = ctx.resolvePlanReview(reviewId, "refine", {feedback: request.feedback});
                if (attempt.accepted) {
                    if (poll?.reviewId === reviewId) stopPoll();
                    acknowledge();
                }
            } finally {
                if (!attempt.accepted && submission === attempt) clearSubmission();
            }
        }, 100);
        poll = {reviewId, stop: () => ctx.clearTimer(timer)};
    });
    pi.on("plan_review_resolved", e => {
        if (e.sessionId === session && poll?.reviewId === e.reviewId) stopPoll();
        const planContent = plans.get(e.reviewId);
        plans.delete(e.reviewId);
        hook(e.type, {choice: e.choice, planContent});
        if (e.sessionId !== session || submission?.reviewId !== e.reviewId) return;
        if (e.choice !== "refine" || e.by !== "extension") {
            clearSubmission();
            return;
        }
        submission.resolved = true;
        acknowledge();
    });
    pi.on("message_start", (e, ctx) => {
        if (!submission || !main || e.message.role !== "user" ||
            ctx.sessionManager.getSessionId() !== submission.request.session) return;
        const {content} = e.message;
        const text = typeof content === "string" ? content :
            content.filter(part => part.type === "text").map(part => part.text).join("");
        if (text !== submission.request.feedback) return;
        submission.prompted = true;
        acknowledge();
    });
    pi.on("tool_approval_requested", e => hook(e.type, {question: e.prompt.full}));
    pi.on("tool_approval_resolved", e => hook(e.type));
    pi.on("tool_execution_start", e => {
        const args = e.args;
        if (e.toolName === "ask" && args && typeof args === "object" && "html" in args)
            hook(e.type, {toolName: e.toolName, html: args.html});
    });
    pi.on("tool_execution_end", e => {
        const toolName = e.toolName;
        if (toolName === "ask") return hook(e.type, {toolName});
        if (e.isError || (toolName !== "edit" && toolName !== "write")) return;
        type File = {sourcePath?: string, path?: string};
        const {details} = e.result as {details?: File & {perFileResults?: File[], resolvedPath?: string}};
        if (!details) return;
        const paths = toolName === "write" ? [details.resolvedPath] :
            (details.perFileResults ?? [details]).flatMap(file => [file.sourcePath, file.path]);
        const changed = [...new Set(paths.filter(Boolean))];
        if (changed.length) hook(e.type, {toolName, paths: changed});
    });
}

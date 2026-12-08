import { spawnSync } from "node:child_process";
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent";

export default function (pi: ExtensionAPI) {
    if (!process.env.WAVEDEV_CHAT) return;
    const [command, ...prefix] = JSON.parse(process.env.WAVEDEV_ARGV!);
    function run(args: string[], input?: unknown) {
        const result = spawnSync(command, [...prefix, ...args], {
            input: JSON.stringify(input), encoding: "utf8", maxBuffer: 16 * 1024 * 1024,
        });
        if (result.error) throw result.error;
        if (result.status !== 0) {
            const error = result.stdout && JSON.parse(result.stdout).error;
            throw new Error(error || result.stderr || `wavedev exited ${result.status}`);
        }
        return result.stdout;
    }
    const schemas = JSON.parse(run(["tool", "--list"]));
    const names = new Set(schemas.map((s: {name: string}) => s.name));
    let main = false;
    for (const {name, description, inputSchema} of schemas) {
        pi.registerTool({
            name, label: name, description, parameters: pi.typebox.Type.Unsafe(inputSchema), loadMode: "essential",
            async execute(_id, args) {
                if (!main) throw new Error("Wave tools belong to the parent chat");
                const result = JSON.parse(run(["tool", name, "--json"], args));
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
    pi.on("session_start", async (e, ctx) => {
        main = ctx.agent.kind === "main";
        if (!main) return pi.setActiveTools(pi.getActiveTools().filter(name => !names.has(name)));
        session = ctx.sessionManager.getSessionId();
        hook(e.type, {session, transcript_path: ctx.sessionManager.getSessionFile()});
    });
    pi.on("session_switch", (e, ctx) => {
        if (!main) return;
        const previous_session = session;
        session = ctx.sessionManager.getSessionId();
        hook(e.type, {previous_session, session, transcript_path: ctx.sessionManager.getSessionFile()});
    });
    pi.on("agent_start", e => hook(e.type));
    // turn_end also fires between tool calls, when the agent isn't idle yet.
    pi.on("agent_end", e => {
        if (e.willContinue || plans.size) return;
        const message = e.messages.findLast(m => m.role === "assistant");
        const last_message = message?.content.filter(part => part.type === "text").map(part => part.text).join("\n");
        hook(e.type, {last_message});
    });
    pi.on("plan_review_requested", e => {
        plans.set(e.reviewId, e.planContent);
        hook(e.type, {planContent: e.planContent});
    });
    pi.on("plan_review_resolved", e => {
        const planContent = plans.get(e.reviewId);
        plans.delete(e.reviewId);
        hook(e.type, {choice: e.choice, planContent});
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

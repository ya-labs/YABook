const HOOK = {{YABOOK_HOOK}};
const PYTHON = {{YABOOK_PYTHON}};

const sessions = new Map();
const pendingStop = new Map();

function textOf(value) {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(textOf).filter(Boolean).join("\n");
  if (!value || typeof value !== "object") return "";
  if (typeof value.text === "string") return value.text;
  if (typeof value.content === "string") return value.content;
  if (typeof value.message === "string") return value.message;
  return "";
}

export function extractText(input) {
  if (!input || typeof input !== "object") return "";
  return textOf(input.text ?? input.message ?? input.content ?? input.parts ?? input.input ?? "");
}

export function normalizeArgs(args) {
  if (!args || typeof args !== "object" || Array.isArray(args)) return args;
  const out = { ...args };
  if (typeof out.filePath === "string" && out.file_path === undefined) out.file_path = out.filePath;
  if (typeof out.oldString === "string" && out.old_string === undefined) out.old_string = out.oldString;
  if (typeof out.newString === "string" && out.new_string === undefined) out.new_string = out.newString;
  return out;
}

export function mapTool(name, args) {
  const input = normalizeArgs(args || {});
  if (name === "bash" || name === "shell") return { kind: "shell", name: "Bash", input };
  if (name === "write" || name === "edit" || name === "patch") return { kind: "edit", name: "Edit", input };
  return { kind: "other", name, input };
}

export function toGeneric(event, sessionID, workspace, extra = {}) {
  const payload = { event, agent: "kilo", session: sessionID, workspace: workspace || process.cwd(), ...extra };
  if (event === "tool.before" || event === "tool.after") {
    const tool = extra.tool || {};
    payload.tool = { name: tool.name || "", kind: tool.kind || "other", input: tool.input || {} };
    if (event === "tool.after") payload.tool.response = tool.response;
  }
  return payload;
}

export function toolFromHook(input, output) {
  const name = String(input?.tool || output?.tool || "");
  const args = output?.args ?? input?.args ?? {};
  const mapped = mapTool(name, args);
  const response = output?.output ?? output?.response ?? output;
  return { name: mapped.name, kind: mapped.kind, input: mapped.input, response };
}

export function decision(result) {
  return result?.decision === "deny" ? "deny" : "observe";
}

export function reason(result) {
  return result?.reason || result?.context || "YABook: ação bloqueada.";
}

function sessionID(input) {
  return input?.sessionID || input?.session?.id || input?.id || input?.properties?.sessionID || "";
}

function workspace(input) {
  return input?.directory || input?.worktree || input?.workspace || input?.project?.path || process.cwd();
}

async function callHook(payload) {
  const proc = Bun.spawn({
    cmd: [PYTHON, HOOK, "--format", "generic"],
    stdin: new TextEncoder().encode(JSON.stringify(payload)),
    stdout: "pipe",
    stderr: "pipe",
  });
  const stdout = await new Response(proc.stdout).text();
  const stderr = await new Response(proc.stderr).text();
  const code = await proc.exited;
  if (code !== 0) throw new Error((stderr || stdout || "hook falhou").slice(0, 500));
  return JSON.parse(stdout);
}

function log(client, message) {
  if (client && typeof client.app?.log === "function") {
    client.app.log({ body: { service: "yabook", level: "error", message } }).catch(() => {});
  } else {
    console.error(message);
  }
}

export default {
  id: "yabook",
  server: async (context) => {
    const client = context.client;
    const publish = async (payload) => {
      try {
        return await callHook(payload);
      } catch (error) {
        log(client, `YABook hook: ${error.message}`);
        return null;
      }
    };
    return {
      event: async (input) => {
        const event = input?.event ?? input;
        const type = event?.type || "";
        if (type === "session.created" || type === "session.compacted") {
          const id = sessionID(event);
          if (!id) return;
          const source = type === "session.compacted" ? "compact" : "startup";
          const result = await publish(toGeneric("session.start", id, workspace(event), { source }));
          sessions.set(id, { context: result?.context || "", injected: false });
        }
        if (type === "session.deleted") {
          const id = sessionID(event);
          if (id) sessions.delete(id);
        }
        if (type === "session.idle") {
          const id = sessionID(event);
          if (!id) return;
          const result = await publish(toGeneric("session.stop", id, workspace(event), { stop_active: false }));
          if (result?.decision === "deny" && result?.reason) pendingStop.set(id, result.reason);
        }
      },
      "chat.message": async (input, output) => {
        const id = sessionID(input);
        const block = pendingStop.get(id);
        if (block) {
          sessions.set(id, { context: block, injected: false });
          pendingStop.delete(id);
        } else if (id && !sessions.has(id)) {
          sessions.set(id, { context: "", injected: false });
        }
        return output;
      },
      "tool.execute.before": async (input, output) => {
        const id = sessionID(input);
        const tool = toolFromHook(input, output);
        const result = await publish(toGeneric("tool.before", id, workspace(input), {
          tool,
          message: extractText(input),
        }));
        if (!result) throw new Error("YABook: hook indisponível; ação bloqueada.");
        if (decision(result) === "deny") throw new Error(reason(result));
        return output;
      },
      "tool.execute.after": async (input, output) => {
        const id = sessionID(input);
        const tool = toolFromHook(input, output);
        await publish(toGeneric("tool.after", id, workspace(input), {
          tool,
          message: extractText(input),
        }));
        return output;
      },
      "experimental.chat.system.transform": async (input, output) => {
        const id = sessionID(input);
        const entry = sessions.get(id);
        if (entry && entry.context && !entry.injected) {
          if (Array.isArray(output.system)) {
            const sample = output.system[0];
            output.system.push(typeof sample === "string" ? entry.context : { type: "text", text: entry.context });
          } else if (Array.isArray(output.messages)) {
            output.messages.push({ role: "system", content: entry.context });
          }
          entry.injected = true;
        }
        return output;
      },
    };
  },
};

export { callHook };

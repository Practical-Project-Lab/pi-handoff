/**
 * pi-handoff: one plugin for task harnesses, evidence-based documents, and team specs.
 *
 * Environment: HANDOFF_PROJECT, HANDOFF_HARNESS_DIR, HANDOFF_HARNESS_STATE, HANDOFF_MEMORY_URL, HANDOFF_MEMORY_SCOPE, HANDOFF_PROJECT_REPO, HANDOFF_PROJECT_PATH, HANDOFF_AUTO_APPROVE,
 * HANDOFF_MODE (docs/configuration.md).
 */

import type { ExtensionAPI } from "@mariozechner/pi-coding-agent";
import { registerHarnessCommand } from "./commands/harness.ts";
import { registerDocumentExtension } from "./document/index.ts";
import { registerEndHook } from "./hooks/end.ts";
import { registerInstructionHooks } from "./hooks/instruction.ts";
import { registerProgressHooks } from "./hooks/progress.ts";
import { Session } from "./session.ts";
import { registerAskTool } from "./tools/ask.ts";
import { registerSpecExtension } from "./spec/index.ts";
import { registerHarnessTool } from "./tools/harness.ts";
import { registerLookupTools } from "./tools/lookup.ts";
import { registerTodoTool } from "./tools/todo.ts";

export default async function piHandoff(pi: ExtensionAPI): Promise<void> {
	const session = new Session(pi);
	registerInstructionHooks(session);
	registerProgressHooks(session);
	registerEndHook(session);
	registerHarnessTool(session);
	registerTodoTool(session);
	registerLookupTools(session);
	registerAskTool(session);
	registerHarnessCommand(session);
	await registerSpecExtension(pi, { beforeCommand: (ctx) => session.reset(ctx) });
	try {
		await registerDocumentExtension(pi, { beforeCommand: (ctx) => session.reset(ctx) });
	} catch (error) {
		const message = `문서 기능을 시작하지 못했습니다. 하네스·Spec은 유지합니다. python3 <pi-handoff>/run.py install 또는 DOCUMENT_AGENT_PYTHON을 확인하세요: ${(error as Error).message}`;
		pi.on("session_start", (_event, ctx) => {
			if (ctx.hasUI) ctx.ui.notify(message, "warning");
			else console.error(`[pi-handoff] ${message}`);
		});
	}
}

/**
 * pi-handoff: for every user instruction, pi works by the user's harness for that kind of task. docs/ explains it.
 *
 * Environment: HANDOFF_SERVER_URL, HANDOFF_PROJECT, HANDOFF_PROJECT_REPO, HANDOFF_PROJECT_PATH, HANDOFF_AUTO_APPROVE,
 * HANDOFF_MODE (docs/configuration.md).
 */

import type { ExtensionAPI } from "@mariozechner/pi-coding-agent";
import { registerHarnessCommand } from "./commands/harness.ts";
import { registerEndHook } from "./hooks/end.ts";
import { registerInstructionHooks } from "./hooks/instruction.ts";
import { registerProgressHooks } from "./hooks/progress.ts";
import { Session } from "./session.ts";
import { registerAskTool } from "./tools/ask.ts";
import { registerHarnessTool } from "./tools/harness.ts";
import { registerLookupTools } from "./tools/lookup.ts";
import { registerTodoTool } from "./tools/todo.ts";

export default function piHandoff(pi: ExtensionAPI): void {
	const session = new Session(pi);
	registerInstructionHooks(session);
	registerProgressHooks(session);
	registerEndHook(session);
	registerHarnessTool(session);
	registerTodoTool(session);
	registerLookupTools(session);
	registerAskTool(session);
	registerHarnessCommand(session);
}

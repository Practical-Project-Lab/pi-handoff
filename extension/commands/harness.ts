/** /harness status | list | show | approve auto|ask | dev on|off | off | on */

import type { ExtensionContext } from "@mariozechner/pi-coding-agent";
import { categoryOf } from "../harness/format.ts";
import { localStore, scope, serverFor } from "../project.ts";
import { render } from "../run/prompt.ts";
import type { Session } from "../session.ts";
import { type Candidate, candidates } from "../storage/catalog.ts";
import { ragClient } from "../storage/rag.ts";
import { paint } from "../ui/diff.ts";
import { reportDiff } from "../ui/report.ts";

async function list(ctx: ExtensionContext): Promise<void> {
	const server = serverFor(ctx.cwd);
	if (!server) return ctx.ui.notify("이 폴더의 프로젝트를 알 수 없습니다.", "warning");
	const local = localStore(server.project);
	const { list, ragError } = await candidates(ragClient(server.url), local, scope());
	const line = (c: Candidate) => {
		const u = c.origin === "local" ? local.usage(c.id) : undefined;
		const where = u ? `로컬 ${u.uses}회${u.published ? ", rag에 올림" : ""}` : "rag";
		return `${c.scope === "global" ? "[전역]" : `[${categoryOf(c)}]`} ${c.name} v${c.version} (${c.id} · ${where})`;
	};
	ctx.ui.notify([...list.map(line), ...(ragError ? [`rag 서버 오류: ${ragError}`] : [])].join("\n") || "하네스 없음", "info");
}

function status(s: Session, ctx: ExtensionContext): void {
	const applied = s.current;
	const blocked = applied?.checked.steps.filter((x) => x.blockers.length && !x.exclude) ?? [];
	const msg = applied
		? `적용 중: ${applied.checked.harnesses.map((h) => `${h.name} v${h.version}`).join(", ") || "없음"}${applied.awaiting ? " (하네스 작성 대기)" : ""}` +
			(blocked.length ? `\n기록대로 못 하는 핵심 단계: ${blocked.map((x) => `S${x.id} ${x.step.step} (${x.blockers.join(", ")})`).join(", ")}` : "") +
			(applied.todo.items.length ? `\n${applied.todo.forUser(s.devMode).join("\n")}` : "")
		: "이번 지시에 적용된 하네스가 없습니다.";
	const server = serverFor(ctx.cwd);
	const where = server ? `${server.project} · ${server.url} (${server.how})` : "연결 없음";
	const approve = s.autoApprove ? "자동 진행" : "확인 후 진행";
	ctx.ui.notify(`${msg}\n모드: ${s.devMode ? "개발" : "사용자"}  하네스 확인: ${approve}  서버: ${where}  범위: ${JSON.stringify(scope())}`, "info");
}

export function registerHarnessCommand(s: Session): void {
	s.pi.registerCommand("harness", {
		description: "handoff: status | list | show | approve auto|ask | dev on|off | off | on",
		handler: async (args, ctx) => {
			const sub = args.trim() || "status";
			if (sub === "off" || sub === "on") {
				s.enabled = sub === "on";
				s.reset(ctx);
				ctx.ui.setStatus("handoff", s.enabled ? "handoff: 켜짐" : "handoff: 꺼짐");
			} else if (sub === "list") {
				await list(ctx);
			} else if (sub === "show") {
				const a = s.current;
				const body = a ? [...paint(reportDiff(a.checked, s.label(a)), true), "── 시스템 프롬프트에 붙인 내용", render(a)] : ["이번 지시에 적용된 하네스가 없습니다."];
				ctx.ui.notify(body.join("\n"), "info");
			} else if (sub === "approve auto" || sub === "approve ask") {
				s.autoApprove = sub === "approve auto";
				ctx.ui.notify(s.autoApprove ? "하네스 확인 후 자동으로 진행합니다." : "하네스 확인 후 진행 여부를 묻습니다.", "info");
			} else if (sub === "dev on" || sub === "dev off") {
				s.devMode = sub === "dev on";
				if (!s.devMode) ctx.ui.setWidget("handoff-dev", undefined);
				ctx.ui.notify(`개발 모드 ${s.devMode ? "켜짐: 다음 지시부터 단계별로 표시" : "꺼짐"}`, "info");
			} else if (sub === "status") {
				status(s, ctx);
			} else {
				ctx.ui.notify(`알 수 없는 하위 명령: ${sub}`, "warning");
			}
		},
	});
}

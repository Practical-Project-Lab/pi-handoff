import type { AgentToolResult, ExtensionAPI, ExtensionContext } from "@mariozechner/pi-coding-agent";

export interface DocumentTool {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
}

export interface DocumentCallResult {
  content: AgentToolResult<unknown>["content"];
  structuredContent?: Record<string, unknown>;
  isError?: boolean;
}

export interface DocumentClient {
  readonly closed: boolean;
  tools(): Promise<DocumentTool[]>;
  call(name: string, args: unknown, signal?: AbortSignal): Promise<DocumentCallResult>;
  close(): void;
}

export interface DocumentExtensionOptions {
  root?: string;
  python?: string;
  env?: NodeJS.ProcessEnv;
  createClient?: (root: string) => DocumentClient;
  beforeCommand?: (ctx: ExtensionContext) => void | Promise<void>;
}

export interface DocumentExtension {
  close(): void;
}

export function registerDocumentExtension(pi: ExtensionAPI, options?: DocumentExtensionOptions): Promise<DocumentExtension>;
export default function documentExtension(pi: ExtensionAPI): Promise<DocumentExtension>;

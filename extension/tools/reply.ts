/** A text tool result. */
export const reply = (text: string) => ({ content: [{ type: "text" as const, text }], details: {} });

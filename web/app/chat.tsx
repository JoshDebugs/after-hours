"use client";

import { useCallback, useEffect, useRef, useState } from "react";

type ChatMessage = {
  role: "user" | "assistant" | "system";
  content: string;
  tools?: { tool: string; arguments: Record<string, unknown> }[];
};

type ChatResponse = {
  reply: string;
  tools_used?: { tool: string; arguments: Record<string, unknown> }[];
  error?: string;
};

const SUGGESTIONS = [
  "What's hot in Mumbai this weekend?",
  "Find me free networking events in Bangalore",
  "Any comedy shows tonight?",
  "Tell me about Armaan Malik's concert",
];

/** Tiny markdown → HTML for the agent's replies. Handles **bold**, *italic*,
 *  links, and bullet lines. Inline only — sanitizes via DOMPurify-like rules
 *  (we never pass user text through this; only model output). */
function renderMarkdown(src: string): string {
  // Escape HTML first
  let s = src
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");

  // Headings (###)
  s = s.replace(/^###\s+(.+)$/gm, "<h4>$1</h4>");

  // Links [text](url)
  s = s.replace(
    /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>',
  );

  // Bold + italic
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");

  // Bullet lines
  const lines = s.split("\n");
  const out: string[] = [];
  let inUl = false;
  for (const line of lines) {
    const m = /^\s*[-•]\s+(.+)$/.exec(line);
    if (m) {
      if (!inUl) { out.push("<ul>"); inUl = true; }
      out.push(`<li>${m[1]}</li>`);
    } else {
      if (inUl) { out.push("</ul>"); inUl = false; }
      out.push(line);
    }
  }
  if (inUl) out.push("</ul>");

  // Paragraphs from blank lines
  return out
    .join("\n")
    .replace(/\n{2,}/g, "</p><p>")
    .replace(/^/, "<p>")
    .concat("</p>")
    .replace(/<p>\s*<\/p>/g, "")
    .replace(/<p>(<h4>.*?<\/h4>)<\/p>/g, "$1")
    .replace(/<p>(<ul>[\s\S]*?<\/ul>)<\/p>/g, "$1");
}

export function ChatPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, sending]);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  const send = useCallback(async (text: string) => {
    const userMsg: ChatMessage = { role: "user", content: text };
    const next = [...messages, userMsg];
    setMessages(next);
    setInput("");
    setSending(true);

    try {
      const r = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: next.map((m) => ({ role: m.role, content: m.content })),
        }),
      });
      const data: ChatResponse = await r.json();
      setMessages((curr) => [
        ...curr,
        { role: "assistant", content: data.reply, tools: data.tools_used },
      ]);
    } catch (e) {
      setMessages((curr) => [
        ...curr,
        { role: "assistant", content: `Network error: ${e instanceof Error ? e.message : String(e)}` },
      ]);
    } finally {
      setSending(false);
    }
  }, [messages]);

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const t = input.trim();
    if (!t || sending) return;
    send(t);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      onSubmit(e as unknown as React.FormEvent);
    }
  };

  return (
    <>
      <div className={`chat-overlay${open ? " open" : ""}`} onClick={onClose} />
      <aside className={`chat-panel${open ? " open" : ""}`} aria-hidden={!open}>
        <header className="chat-head">
          <div>
            <div className="chat-title">After Hours · Agent</div>
            <div className="chat-sub">Ask anything about the feed. It uses live tools.</div>
          </div>
          <button className="chat-close" onClick={onClose} aria-label="Close">×</button>
        </header>

        <div className="chat-body" ref={scrollRef}>
          {messages.length === 0 && (
            <div className="chat-welcome">
              <p>
                I have tools to search the feed, pull event details, find
                similar events, and reason about dates. Try:
              </p>
              <div className="chat-suggestions">
                {SUGGESTIONS.map((s) => (
                  <button key={s} className="chat-suggestion" onClick={() => send(s)}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m, i) => (
            <div key={i} className={`chat-msg chat-${m.role}`}>
              {m.role === "user" ? (
                <div className="chat-bubble">{m.content}</div>
              ) : (
                <>
                  {m.tools && m.tools.length > 0 && (
                    <div className="chat-tools">
                      {m.tools.map((t, j) => (
                        <span key={j} className="chat-tool" title={JSON.stringify(t.arguments)}>
                          ⚙ {t.tool}
                          {Object.keys(t.arguments).length > 0 && (
                            <span className="chat-tool-args">
                              ({Object.entries(t.arguments).map(([k, v]) => `${k}=${v}`).join(", ")})
                            </span>
                          )}
                        </span>
                      ))}
                    </div>
                  )}
                  <div
                    className="chat-bubble chat-bubble-assistant"
                    dangerouslySetInnerHTML={{ __html: renderMarkdown(m.content) }}
                  />
                </>
              )}
            </div>
          ))}

          {sending && (
            <div className="chat-msg chat-assistant">
              <div className="chat-bubble chat-bubble-assistant chat-typing">
                <span /><span /><span />
              </div>
            </div>
          )}
        </div>

        <form className="chat-input-wrap" onSubmit={onSubmit}>
          <textarea
            ref={inputRef}
            className="chat-input"
            placeholder="Ask the agent…"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            rows={1}
            disabled={sending}
          />
          <button
            type="submit"
            className="chat-send"
            disabled={sending || !input.trim()}
          >
            ↵
          </button>
        </form>
      </aside>
    </>
  );
}

export function ChatLauncher({ onClick }: { onClick: () => void }) {
  return (
    <button className="chat-launcher" onClick={onClick} aria-label="Open agent">
      <span className="chat-launcher-icon">✦</span>
      <span className="chat-launcher-label">Ask the agent</span>
    </button>
  );
}

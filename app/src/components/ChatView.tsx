import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { useChat } from "@/store/chat";

export function ChatView() {
  const { t } = useTranslation();
  const messages = useChat((s) => s.messages);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  if (messages.length === 0) {
    return (
      <div className="flex-1 flex items-center justify-center text-slate-500 text-sm px-8 text-center">
        {t("emptyChat")}
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto px-3 py-4 space-y-3">
      {messages.map((m) => (
        <div key={m.id} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
          <div
            className={`max-w-[80%] rounded-2xl px-4 py-2 text-[15px] leading-snug ${
              m.role === "user"
                ? "bg-accent text-white rounded-br-sm"
                : "bg-panel text-slate-100 rounded-bl-sm"
            }`}
          >
            {m.text || (m.pending ? "…" : "")}
            {m.pending && <span className="inline-block ml-1 animate-pulse">▋</span>}
          </div>
        </div>
      ))}
      <div ref={endRef} />
    </div>
  );
}

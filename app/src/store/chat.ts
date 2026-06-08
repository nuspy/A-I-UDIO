import { create } from "zustand";

export type Role = "user" | "assistant";

export interface Media {
  kind: "image" | "video";
  url: string;
}

export interface Message {
  id: string;
  role: Role;
  text: string;
  pending?: boolean; // risposta in streaming non ancora completa
  media?: Media;     // immagine/video allegati
}

export type Phase = "idle" | "listening" | "reasoning" | "speaking";

interface ChatState {
  messages: Message[];
  phase: Phase;
  connected: boolean;
  setPhase: (p: Phase) => void;
  setConnected: (c: boolean) => void;
  addUser: (text: string) => void;
  addMedia: (role: Role, media: Media) => void;
  startAssistant: () => string; // ritorna l'id del messaggio in streaming
  appendAssistant: (id: string, chunk: string) => void;
  finishAssistant: (id: string) => void;
  clear: () => void;
}

let counter = 0;
const newId = () => `m${Date.now()}_${counter++}`;

export const useChat = create<ChatState>((set) => ({
  messages: [],
  phase: "idle",
  connected: false,
  setPhase: (p) => set({ phase: p }),
  setConnected: (c) => set({ connected: c }),
  addUser: (text) =>
    set((s) => ({ messages: [...s.messages, { id: newId(), role: "user", text }] })),
  addMedia: (role, media) =>
    set((s) => ({ messages: [...s.messages, { id: newId(), role, text: "", media }] })),
  startAssistant: () => {
    const id = newId();
    set((s) => ({ messages: [...s.messages, { id, role: "assistant", text: "", pending: true }] }));
    return id;
  },
  appendAssistant: (id, chunk) =>
    set((s) => ({
      messages: s.messages.map((m) => (m.id === id ? { ...m, text: m.text + chunk } : m)),
    })),
  finishAssistant: (id) =>
    set((s) => ({
      messages: s.messages.map((m) => (m.id === id ? { ...m, pending: false } : m)),
    })),
  clear: () => set({ messages: [] }),
}));

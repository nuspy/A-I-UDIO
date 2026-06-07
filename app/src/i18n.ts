import i18n from "i18next";
import { initReactI18next } from "react-i18next";

const resources = {
  it: {
    translation: {
      title: "callAPIcall Voice",
      connect: "Connetti",
      connected: "Connesso",
      disconnected: "Non connesso",
      settings: "Impostazioni",
      gatewayUrl: "URL gateway",
      token: "Token",
      language: "Lingua",
      voice: "Voce",
      save: "Salva",
      holdToTalk: "Tieni premuto per parlare",
      continuousHint: "Trascina su per ascolto continuo",
      listening: "In ascolto…",
      reasoning: "Elaboro…",
      speaking: "Risposta…",
      idle: "Pronto",
      clearChat: "Pulisci chat",
      emptyChat: "Premi e parla per iniziare.",
      tapToCall: "Tocca per parlare",
      tapToHangup: "Tocca per chiudere",
      duplexHint: "Comunicazione continua (auricolare/BT)",
      outEarpiece: "Auricolare",
      outSpeaker: "Viva voce",
      outBluetooth: "Bluetooth",
    },
  },
  en: {
    translation: {
      title: "callAPIcall Voice",
      connect: "Connect",
      connected: "Connected",
      disconnected: "Disconnected",
      settings: "Settings",
      gatewayUrl: "Gateway URL",
      token: "Token",
      language: "Language",
      voice: "Voice",
      save: "Save",
      holdToTalk: "Hold to talk",
      continuousHint: "Drag up for continuous",
      listening: "Listening…",
      reasoning: "Thinking…",
      speaking: "Replying…",
      idle: "Ready",
      clearChat: "Clear chat",
      emptyChat: "Press and talk to start.",
      tapToCall: "Tap to talk",
      tapToHangup: "Tap to end",
      duplexHint: "Continuous comms (earpiece/BT)",
      outEarpiece: "Earpiece",
      outSpeaker: "Speaker",
      outBluetooth: "Bluetooth",
    },
  },
};

i18n.use(initReactI18next).init({
  resources,
  lng: "it",
  fallbackLng: "en",
  interpolation: { escapeValue: false },
});

export default i18n;

import { useCallback, useEffect, useRef, useState } from "react";

// Speech recognition is built into Chrome, Edge and Safari, but has no TypeScript types yet.
type Recognition = {
  lang: string;
  interimResults: boolean;
  onresult: (e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  onend: () => void;
  onerror: (e: { error: string }) => void;
  start(): void;
  stop(): void;
};
const Engine = ((window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition) as
  | (new () => Recognition)
  | undefined;

export type VoiceLang = "en-IN" | "hi-IN";

/** Speech in and out. `onText` gets the words so far, `onDone` the finished sentence. */
export function useVoice(onText: (text: string) => void, onDone: (text: string) => void) {
  const [listening, setListening] = useState(false);
  const [problem, setProblem] = useState("");
  const [lang, setLang] = useState<VoiceLang>("en-IN");
  const current = useRef<Recognition | null>(null);

  const listen = useCallback(() => {
    if (!Engine) return;
    if (current.current) return current.current.stop();
    speechSynthesis.cancel(); // do not listen to our own voice
    const r = new Engine();
    let heard = "";
    r.lang = lang;
    r.interimResults = true;
    r.onresult = (e) => {
      heard = Array.from(e.results, (alternatives) => alternatives[0].transcript).join(" ");
      onText(heard);
    };
    r.onerror = (e) =>
      setProblem(
        e.error === "not-allowed"
          ? "Allow the microphone in your browser to order by voice."
          : e.error === "no-speech"
            ? "No speech was heard. Tap the microphone and try again."
            : "Voice input stopped. Try again, or type instead.",
      );
    r.onend = () => {
      current.current = null;
      setListening(false);
      if (heard.trim()) onDone(heard.trim());
    };
    current.current = r;
    setProblem("");
    setListening(true);
    r.start();
  }, [lang, onText, onDone]);

  useEffect(() => () => current.current?.stop(), []);

  return { supported: Boolean(Engine), listening, listen, problem, lang, setLang };
}

export function speak(text: string) {
  const plain = text.replace(/[*_#`]/g, "").replace(/₹/g, "rupees ");
  const speech = new SpeechSynthesisUtterance(plain);
  speech.lang = /[\u0900-\u097F]/.test(plain) ? "hi-IN" : "en-IN";
  speechSynthesis.cancel();
  speechSynthesis.speak(speech);
}

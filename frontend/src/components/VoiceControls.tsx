import { useEffect, useRef, useState } from "react";

interface Props {
  /**
   * Called with the recognised transcript (interim *and* final) so the parent
   * can push live text straight into the chat input.
   */
  onTranscript: (text: string) => void;
  /** Text to speak aloud (the latest assistant answer). */
  speakText?: string;
}

// Minimal typings for the Web Speech API (not in the default DOM lib).
interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onresult: ((event: any) => void) | null;
  onerror: ((event: any) => void) | null;
  onend: (() => void) | null;
}

// Per MDN Web Speech API spec: en-US, interim results on, non-continuous.
function getRecognition(): SpeechRecognitionLike | null {
  const w = window as any;
  const Ctor = w.SpeechRecognition || w.webkitSpeechRecognition;
  if (!Ctor) return null;
  const recognition: SpeechRecognitionLike = new Ctor();
  recognition.lang = "en-US";
  recognition.interimResults = true;
  recognition.continuous = false;
  return recognition;
}

// Visible inline hints for the browser error codes we care about.
const ERROR_HINTS: Record<string, string> = {
  network: "Network error — check your connection and try again.",
  "not-allowed": "Microphone blocked — allow mic access in your browser.",
  "no-speech": "No speech detected — try again and speak clearly.",
};

export default function VoiceControls({ onTranscript, speakText }: Props) {
  const [listening, setListening] = useState(false);
  const [micSupported, setMicSupported] = useState(false);
  const [ttsSupported, setTtsSupported] = useState(false);
  const [autoSpeak, setAutoSpeak] = useState(false);
  const [hint, setHint] = useState<string | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const autoSpeakRef = useRef(false);
  // Keep the latest callback in a ref so the recognition handlers stay stable.
  const onTranscriptRef = useRef(onTranscript);

  useEffect(() => {
    onTranscriptRef.current = onTranscript;
  }, [onTranscript]);

  useEffect(() => {
    autoSpeakRef.current = autoSpeak;
  }, [autoSpeak]);

  useEffect(() => {
    setTtsSupported("speechSynthesis" in window);
    const recognition = getRecognition();
    if (!recognition) {
      setMicSupported(false);
      return;
    }
    setMicSupported(true);

    recognition.onresult = (event: any) => {
      // Reconstruct the full transcript from every result (interim + final).
      let transcript = "";
      for (let i = 0; i < event.results.length; i += 1) {
        transcript += event.results[i][0]?.transcript ?? "";
      }
      if (transcript) onTranscriptRef.current(transcript);
    };
    recognition.onend = () => setListening(false);
    recognition.onerror = (event: any) => {
      const code = event?.error as string | undefined;
      if (code && ERROR_HINTS[code]) setHint(ERROR_HINTS[code]);
      setListening(false);
    };
    recognitionRef.current = recognition;
  }, []);

  // Read new assistant answers aloud when the toggle is on.
  useEffect(() => {
    if (autoSpeakRef.current && speakText && ttsSupported) {
      speak(speakText);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [speakText]);

  const startListening = () => {
    const recognition = recognitionRef.current;
    if (!recognition || listening) return;
    setHint(null);
    try {
      recognition.start();
      setListening(true);
    } catch {
      setListening(false);
    }
  };

  const stopListening = () => {
    const recognition = recognitionRef.current;
    if (!recognition) return;
    try {
      // Always stop() (never abort()) so the final result is delivered.
      recognition.stop();
    } catch {
      /* ignore */
    }
    setListening(false);
  };

  const toggleListening = () => {
    if (listening) stopListening();
    else startListening();
  };

  const speak = (text?: string) => {
    const value = text ?? speakText;
    if (!value || !("speechSynthesis" in window)) return;
    const utterance = new SpeechSynthesisUtterance(value);
    utterance.lang = "en-US";
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(utterance);
  };

  const toggleAutoSpeak = () => {
    setAutoSpeak((prev) => {
      const next = !prev;
      if (next) speak();
      else if ("speechSynthesis" in window) window.speechSynthesis.cancel();
      return next;
    });
  };

  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        onClick={toggleListening}
        disabled={!micSupported}
        title={
          micSupported
            ? "Click to start/stop speech recognition"
            : "Speech recognition is not supported in this browser"
        }
        className={`rounded-full px-3 py-1.5 text-sm font-medium transition ${
          listening
            ? "bg-rose-500 text-white"
            : "bg-slate-100 text-slate-700 hover:bg-slate-200"
        } disabled:cursor-not-allowed disabled:opacity-40`}
      >
        {listening ? "● Listening… Click to stop" : "🎤 Click to speak"}
      </button>

      {hint && (
        <span className="text-[11px] font-medium text-rose-600">{hint}</span>
      )}

      <button
        type="button"
        onClick={toggleAutoSpeak}
        disabled={!ttsSupported || !speakText}
        title={
          ttsSupported
            ? "Toggle read-aloud of assistant answers"
            : "Speech synthesis is not supported in this browser"
        }
        className={`rounded-full px-3 py-1.5 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-40 ${
          autoSpeak
            ? "bg-brand-600 text-white hover:bg-brand-700"
            : "bg-slate-100 text-slate-700 hover:bg-slate-200"
        }`}
      >
        {autoSpeak ? "🔊 Read-aloud: on" : "🔈 Read-aloud: off"}
      </button>
    </div>
  );
}

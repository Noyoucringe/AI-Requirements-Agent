import { useEffect, useRef, useState } from "react";
import { Mic, Square } from "lucide-react";

export function Voice({
  onFile,
  onError,
  onActive,
}: {
  onFile: (file: File) => void;
  onError: (error: string) => void;
  onActive: (v: boolean) => void;
}) {
  const [state, setState] = useState<"idle" | "starting" | "recording">("idle");
  const [seconds, setSeconds] = useState(0);
  const recorder = useRef<MediaRecorder | null>(null);
  const live = useRef(true);
  const stream = useRef<MediaStream | null>(null);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      if (recorder.current?.state === "recording") recorder.current.stop();
      stream.current?.getTracks().forEach((track) => track.stop());
    };
  }, []);
  useEffect(() => {
    if (state !== "recording") return;
    const start = Date.now();
    const timer = setInterval(
      () => setSeconds(Math.floor((Date.now() - start) / 1000)),
      250,
    );
    return () => clearInterval(timer);
  }, [state]);
  async function start() {
    try {
      setState("starting");
      onActive(true);
      if (
        !navigator.mediaDevices?.getUserMedia ||
        typeof MediaRecorder === "undefined"
      )
        throw new Error(
          "Microphone recording needs a supported browser on localhost.",
        );
      const media = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!live.current) {
        media.getTracks().forEach((t) => t.stop());
        return;
      }
      stream.current = media;
      const mime = [
        "audio/webm;codecs=opus",
        "audio/ogg;codecs=opus",
        "audio/mp4",
      ].find((type) => MediaRecorder.isTypeSupported(type));
      const rec = new MediaRecorder(
        media,
        mime ? { mimeType: mime } : undefined,
      );
      recorder.current = rec;
      const chunks: BlobPart[] = [];
      rec.ondataavailable = (e) => {
        if (e.data.size) chunks.push(e.data);
      };
      rec.onstop = () => {
        media.getTracks().forEach((t) => t.stop());
        if (!live.current) return;
        const ext = rec.mimeType.includes("ogg")
          ? "ogg"
          : rec.mimeType.includes("mp4")
            ? "m4a"
            : "webm";
        onFile(
          new File(
            chunks,
            "Voice recording " +
              new Date().toISOString().replace(/[:.]/g, "-") +
              "." +
              ext,
            { type: rec.mimeType },
          ),
        );
        setState("idle");
        onActive(false);
      };
      rec.onerror = () => onError("The browser could not finish recording.");
      rec.start(1000);
      setSeconds(0);
      setState("recording");
    } catch (err) {
      stream.current?.getTracks().forEach((t) => t.stop());
      onError(err instanceof Error ? err.message : "Microphone unavailable.");
      setState("idle");
      onActive(false);
    }
  }
  return (
    <div className="capture">
      <Mic size={30} />
      <strong>
        {state === "recording"
          ? "Recording · " +
            Math.floor(seconds / 60) +
            ":" +
            String(seconds % 60).padStart(2, "0")
          : "Record a voice note"}
      </strong>
      <button
        type="button"
        disabled={state === "starting"}
        onClick={() =>
          state === "recording" ? recorder.current?.stop() : void start()
        }
      >
        {state === "recording" ? <Square /> : <Mic />}
        {state === "recording"
          ? "Stop recording"
          : state === "starting"
            ? "Opening microphone…"
            : "Start recording"}
      </button>
    </div>
  );
}

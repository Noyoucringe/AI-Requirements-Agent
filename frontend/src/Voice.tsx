import { useEffect, useRef, useState } from "react";
import { Mic, MicOff, Square } from "lucide-react";

/** Upper bound on one recording, enforced in the browser by stopping automatically. */
export const MAX_RECORDING_SECONDS = 60 * 60;

const clock = (s: number) =>
  Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");

export function Voice({
  onFile,
  onError,
  onActive,
  disabled = false,
}: {
  onFile: (file: File) => void;
  onError: (error: string) => void;
  onActive: (v: boolean) => void;
  disabled?: boolean;
}) {
  const [state, setState] = useState<"idle" | "starting" | "recording" | "denied">("idle");
  const [seconds, setSeconds] = useState(0);
  const [level, setLevel] = useState(0);
  const recorder = useRef<MediaRecorder | null>(null);
  const live = useRef(true);
  const stream = useRef<MediaStream | null>(null);
  const audio = useRef<AudioContext | null>(null);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      if (recorder.current?.state === "recording") recorder.current.stop();
      stream.current?.getTracks().forEach((track) => track.stop());
      void audio.current?.close().catch(() => undefined);
    };
  }, []);
  useEffect(() => {
    if (state !== "recording") return;
    const start = Date.now();
    const timer = setInterval(() => {
      const elapsed = Math.floor((Date.now() - start) / 1000);
      setSeconds(elapsed);
      if (elapsed >= MAX_RECORDING_SECONDS && recorder.current?.state === "recording")
        recorder.current.stop();
    }, 250);
    return () => clearInterval(timer);
  }, [state]);

  function meter(media: MediaStream) {
    // The level meter reads the real microphone signal; it is skipped where unsupported.
    try {
      const context = new AudioContext();
      audio.current = context;
      const analyser = context.createAnalyser();
      analyser.fftSize = 256;
      context.createMediaStreamSource(media).connect(analyser);
      const data = new Uint8Array(analyser.frequencyBinCount);
      const tick = () => {
        if (!live.current || recorder.current?.state !== "recording") return;
        analyser.getByteTimeDomainData(data);
        let peak = 0;
        for (const v of data) peak = Math.max(peak, Math.abs(v - 128));
        setLevel(Math.min(100, Math.round((peak / 128) * 160)));
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    } catch {
      audio.current = null;
    }
  }

  async function start() {
    try {
      setState("starting");
      onActive(true);
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined")
        throw new Error("Microphone recording needs a supported browser on localhost.");
      const media = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!live.current) {
        media.getTracks().forEach((t) => t.stop());
        return;
      }
      stream.current = media;
      const mime = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"].find((type) =>
        MediaRecorder.isTypeSupported(type),
      );
      const rec = new MediaRecorder(media, mime ? { mimeType: mime } : undefined);
      recorder.current = rec;
      const chunks: BlobPart[] = [];
      rec.ondataavailable = (e) => {
        if (e.data.size) chunks.push(e.data);
      };
      rec.onstop = () => {
        media.getTracks().forEach((t) => t.stop());
        void audio.current?.close().catch(() => undefined);
        audio.current = null;
        if (!live.current) return;
        const ext = rec.mimeType.includes("ogg") ? "ogg" : rec.mimeType.includes("mp4") ? "m4a" : "webm";
        onFile(
          new File(
            chunks,
            "Voice recording " + new Date().toISOString().replace(/[:.]/g, "-") + "." + ext,
            { type: rec.mimeType },
          ),
        );
        setLevel(0);
        setState("idle");
        onActive(false);
      };
      rec.onerror = () => onError("The browser could not finish recording.");
      rec.start(1000);
      setSeconds(0);
      setState("recording");
      meter(media);
    } catch (err) {
      stream.current?.getTracks().forEach((t) => t.stop());
      const denied = err instanceof DOMException && err.name === "NotAllowedError";
      onError(
        denied
          ? "Microphone access was blocked. Allow it in the browser's site settings, then try again."
          : err instanceof Error
            ? err.message
            : "Microphone unavailable.",
      );
      setState(denied ? "denied" : "idle");
      onActive(false);
    }
  }

  if (state === "recording")
    return (
      <div className="rec" aria-live="polite">
        <div className="rec-live">
          <span className="rec-dot" aria-hidden />
          <span className="meta">
            Recording · <b>{clock(seconds)}</b> / {clock(MAX_RECORDING_SECONDS)}
          </span>
        </div>
        <div className="row mb" aria-hidden>
          <span className="rec-level">
            <i style={{ width: level + "%" }} />
          </span>
        </div>
        <button type="button" className="btn primary" onClick={() => recorder.current?.stop()}>
          <Square aria-hidden />
          Stop recording
        </button>
        <p className="meta mt-sm">
          Recording continues while you visit other pages. It stops automatically after 60 minutes.
        </p>
      </div>
    );
  return (
    <div className="rec">
      <div className="rec-idle">
        <button
          type="button"
          className="rec-btn"
          disabled={disabled || state === "starting"}
          aria-label={state === "starting" ? "Opening microphone" : "Start talking"}
          onClick={() => void start()}
        >
          {state === "denied" ? <MicOff aria-hidden /> : <Mic aria-hidden />}
        </button>
        <div>
          <b style={{ fontWeight: 500 }}>
            {state === "starting"
              ? "Opening microphone…"
              : state === "denied"
                ? "Microphone blocked"
                : "Start talking"}
          </b>
          <p className="meta">
            {state === "denied"
              ? "Allow microphone access for this site, then select Start talking again."
              : "Describe the need in your own words. The recording is added to the sources and transcribed locally."}
          </p>
        </div>
      </div>
    </div>
  );
}

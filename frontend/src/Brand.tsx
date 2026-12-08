import { useState } from "react";

/**
 * Original Thought Frameworks logo, loaded from locally supplied brand files in /brand.
 * Brand assets are not committed; when they are absent a plain text wordmark is shown.
 */
export function Logo({
  surface,
  height = 26,
  className = "",
}: {
  surface: "dark" | "light";
  height?: number;
  className?: string;
}) {
  const [missing, setMissing] = useState<string | null>(null);
  const file =
    surface === "dark" ? "tf-logo-white-text-192h.png" : "tf-logo-black-text-192h.png";
  if (missing === file)
    return (
      <span className={"wm-fallback " + (surface === "light" ? "light " : "") + className}>
        Thought Frameworks
      </span>
    );
  return (
    <img
      src={"/brand/" + file}
      alt="Thought Frameworks"
      style={{ height }}
      className={className}
      onError={() => setMissing(file)}
    />
  );
}

export function LogoMark({ className = "" }: { className?: string }) {
  const [missing, setMissing] = useState(false);
  if (missing) return <span className={"wm-mark " + className}>TF</span>;
  return (
    <img
      src="/brand/tf-mark-64h.png"
      alt="Thought Frameworks"
      className={className}
      onError={() => setMissing(true)}
    />
  );
}

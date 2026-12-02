import React from "react";

export function HealthBadge({ label, state }: { label: string; state?: string }) {
  const ok = state === "ok";
  const err = state === "error" || state === "missing_scope";
  return (
    <span className={`pill ${ok ? "pill-ok" : err ? "pill-err" : "pill-warn"}`}>
      {label}: {ok ? "OK" : state || "Unchecked"}
    </span>
  );
}

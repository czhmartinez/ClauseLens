import { tr } from "@/locale/language";
import { useEffect, useState } from "react";

import { api } from "@/lib/api";

type Status = "loading" | "online" | "offline";

export function HealthChip() {
  const [status, setStatus] = useState<Status>("loading");

  useEffect(() => {
    let alive = true;
    api.healthz().then(() => alive && setStatus("online")).catch(() => alive && setStatus("offline"));
    return () => { alive = false; };
  }, []);

  const dot =
    status === "online" ? "bg-success" :
    status === "offline" ? "bg-danger" : "bg-[var(--theme-text-3)]";
  const text =
    status === "online" ? "后端在线" :
    status === "offline" ? "后端离线" : "检测中…";
  return (
    <div className="flex items-center gap-2 text-xs" style={{ color: "color-mix(in srgb, var(--theme-text-2) 80%, transparent)" }}>
      <span className={`inline-block h-2 w-2 rounded-full ${dot}`} />
      {tr(text)}
    </div>
  );
}

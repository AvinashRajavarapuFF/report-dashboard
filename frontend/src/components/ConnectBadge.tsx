import { Link } from "react-router-dom";
import { useProviders } from "../api/hooks";

export function ConnectBadge() {
  const { data, isLoading } = useProviders();
  const connected = data?.connected;
  const name = data?.active_name ?? "AI";
  return (
    <Link
      to="/settings"
      className="btn"
      title={connected ? `${name} connected${data?.model ? ` (${data.model})` : ""}` : `Connect ${name}`}
    >
      <span
        aria-hidden
        className="inline-block h-2 w-2 rounded-full"
        style={{ background: isLoading ? "#9c9c9c" : connected ? "#0aac23" : "#dc3c3d" }}
      />
      {isLoading ? "Checking AI…" : connected ? `${name} connected` : `Connect ${name}`}
    </Link>
  );
}

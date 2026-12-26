import { useAppStatus } from "../Articles/StatusNotices";

/** The version of the running Curio, as the backend reports it. */
export default function AppVersion({ className = "" }: { className?: string }) {
  const status = useAppStatus();
  if (!status?.version) return null;
  return (
    <p className={`text-xs text-newspaper-500 break-all ${className}`}>
      Curio {status.version}
    </p>
  );
}

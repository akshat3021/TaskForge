export function duration(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  if (ms < 3_600_000) return `${(ms / 60_000).toFixed(1)} min`;
  return `${(ms / 3_600_000).toFixed(1)} h`;
}
export function successRate(succeeded: number, failed: number): string {
  const total = succeeded + failed;
  return total === 0 ? "—" : `${(succeeded / total * 100).toFixed(1)}%`;
}
export function dateTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
}
export function shortId(value: string | null): string {
  return value ? value.slice(0, 8) : "—";
}

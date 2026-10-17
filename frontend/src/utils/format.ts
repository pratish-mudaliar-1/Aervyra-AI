/**
 * frontend/src/utils/format.ts
 * ----------------------------
 * Centralized formatting utilities with Indian Standard Time (IST, UTC+5:30) conversion.
 */

/**
 * Format an ISO timestamp string or Date into Indian Standard Time (IST).
 * @param ts ISO timestamp string or Date object
 * @param options Formatting options
 * @returns Human-readable IST string, e.g. "17 Oct 2026, 15:30:45 IST" or "15:30:45 IST"
 */
export function formatIST(
  ts: string | number | Date | null | undefined,
  options?: { timeOnly?: boolean; dateOnly?: boolean; includeSeconds?: boolean }
): string {
  if (!ts) return "--";

  try {
    const date = typeof ts === "object" && ts instanceof Date ? ts : new Date(ts);
    if (isNaN(date.getTime())) {
      return String(ts);
    }

    const includeSec = options?.includeSeconds !== false;

    if (options?.timeOnly) {
      return (
        date.toLocaleTimeString("en-IN", {
          timeZone: "Asia/Kolkata",
          hour12: false,
          hour: "2-digit",
          minute: "2-digit",
          second: includeSec ? "2-digit" : undefined,
        }) + " IST"
      );
    }

    if (options?.dateOnly) {
      return (
        date.toLocaleDateString("en-IN", {
          timeZone: "Asia/Kolkata",
          year: "numeric",
          month: "short",
          day: "2-digit",
        }) + " IST"
      );
    }

    // Default: Full date and time in IST
    const datePart = date.toLocaleDateString("en-IN", {
      timeZone: "Asia/Kolkata",
      year: "numeric",
      month: "short",
      day: "2-digit",
    });

    const timePart = date.toLocaleTimeString("en-IN", {
      timeZone: "Asia/Kolkata",
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: includeSec ? "2-digit" : undefined,
    });

    return `${datePart}, ${timePart} IST`;
  } catch {
    return String(ts);
  }
}

/**
 * Format currency in Indian Rupees (₹).
 */
export function formatRupees(amount: number | null | undefined): string {
  if (amount === null || amount === undefined || isNaN(amount)) return "₹0.00";
  return `₹${amount.toFixed(2)}`;
}

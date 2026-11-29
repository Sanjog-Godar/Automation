export type AttendanceStatus = 'present' | 'absent_holiday' | 'absent_replacement';

export interface AttendanceLog {
  /**
   * ISO date string in the format YYYY-MM-DD, maps to Supabase log_date.
   */
  log_date: string;
  status: AttendanceStatus;
  /**
   * Extra income for additional trips done on a Present day.
   */
  extra_trip_income: number;
  /**
   * Expected extra tip amount (tracked separately from salary).
   */
  extra_tip_amount?: number | null;
  /**
   * Short note about where the tip came from.
   */
  extra_tip_note?: string | null;
  /**
   * Starting kilometer reading for the day.
   */
  km_start?: number | null;
  /**
   * Ending kilometer reading for the day.
   */
  km_end?: number | null;
  /**
   * Total kilometers run for the day (km_end - km_start).
   */
  km_total?: number | null;
  /**
   * Advance / partial salary amount received on this day from company.
   */
  advance_amount?: number | null;
  /**
   * Note about the advance payment received.
   */
  advance_note?: string | null;
  /**
   * Per-date replacement deduction price (defaults to REPLACEMENT_DEDUCTION = 3000 when null).
   */
  replacement_cost?: number | null;
}

export interface MonthlySummary {
  totalPresentDays: number;
  totalReplacementDays: number;
  totalExtraIncome: number;
  totalExtraTips: number;
  totalAdvanceReceived: number;
  totalKm: number;
  grossIncome: number;
  totalDeductions: number;
  netIncome: number;
}

export interface FuelBill {
  id?: number;
  start_date: string; // YYYY-MM-DD
  end_date: string; // YYYY-MM-DD
  total_km: number;
  expected_liters: number;
  actual_liters?: number | null;
  created_at?: string;
}

export const DAILY_WAGE = 1200;
export const REPLACEMENT_DEDUCTION = 3000;

/**
 * Returns the effective replacement deduction for a log entry.
 * Uses per-date `replacement_cost` when set, defaulting to `REPLACEMENT_DEDUCTION` (3000).
 */
export function getEffectiveReplacementCost(log: AttendanceLog): number {
  if (log.status !== 'absent_replacement') return 0;
  return log.replacement_cost != null && log.replacement_cost >= 0
    ? Number(log.replacement_cost)
    : REPLACEMENT_DEDUCTION;
}

/**
 * Returns true if the log's KM was auto-calculated for a Replace day
 * (status is absent_replacement, km_total > 0, and no manual km_start / km_end).
 */
export function isAutoCalculatedReplaceKm(log: AttendanceLog): boolean {
  return (
    log.status === 'absent_replacement' &&
    log.km_total != null &&
    log.km_total > 0 &&
    (log.km_start == null || log.km_start === 0) &&
    (log.km_end == null || log.km_end === 0)
  );
}

/**
 * Calculates the alternating-day average KM within the same BS month for a Replace date.
 * Example: for BS day 15 (index 14), checks days 13, 11, 9, 7, 5, 3, 1 in the same month
 * that have a recorded km_total > 0, and returns the rounded average.
 */
export function calculateAlternatingAvgKm(
  fullMonthLogs: AttendanceLog[],
  targetLogDate: string
): number | null {
  const targetIndex = fullMonthLogs.findIndex((l) => l.log_date === targetLogDate);
  if (targetIndex < 0) return null;

  let sum = 0;
  let count = 0;
  for (let i = targetIndex - 2; i >= 0; i -= 2) {
    const km = fullMonthLogs[i].km_total;
    if (km != null && km > 0) {
      sum += Number(km);
      count += 1;
    }
  }

  if (count === 0) return null;
  return Math.round(sum / count);
}

/**
 * Dynamically resolves missing KM on any Replace day using the alternating-day month average.
 * Ensures existing Replace records in the database immediately display and sum their calculated KM.
 */
export function resolveReplaceAvgKmLogs<T extends AttendanceLog & { isUnselected?: boolean }>(
  logs: T[]
): T[] {
  return logs.map((log) => {
    if (
      !log.isUnselected &&
      log.status === 'absent_replacement' &&
      (log.km_total == null || log.km_total <= 0)
    ) {
      const avgKm = calculateAlternatingAvgKm(logs, log.log_date);
      if (avgKm != null && avgKm > 0) {
        return {
          ...log,
          km_start: null,
          km_end: null,
          km_total: avgKm,
        };
      }
    }
    return log;
  });
}

/**
 * Decomposes an extra tip note into whether it came from Upaye and the clean location note.
 * Mirrors Flutter `ExtraTripDialog.parseUpayeNote`.
 */
export function parseUpayeNote(rawNote?: string | null): { isUpaye: boolean; cleanNote: string } {
  if (!rawNote || rawNote.trim().length === 0) {
    return { isUpaye: false, cleanNote: '' };
  }
  const trimmed = rawNote.trim();
  const lower = trimmed.toLowerCase();

  if (lower === 'upaye' || lower === 'upaya' || trimmed === 'उपाय') {
    return { isUpaye: true, cleanNote: '' };
  }

  const prefixes = [
    'upaye - ',
    'upaya - ',
    'upaye: ',
    'upaya: ',
    'उपाय - ',
    'उपाय: ',
    'upaye ',
    'upaya ',
    'उपाय ',
  ];

  for (const prefix of prefixes) {
    if (lower.startsWith(prefix) || trimmed.startsWith(prefix)) {
      return { isUpaye: true, cleanNote: trimmed.slice(prefix.length).trim() };
    }
  }

  if (lower.startsWith('[upaye]') || lower.startsWith('[upaya]') || trimmed.startsWith('[उपाय]')) {
    const closeIdx = trimmed.indexOf(']');
    return { isUpaye: true, cleanNote: trimmed.slice(closeIdx + 1).trim() };
  }

  return { isUpaye: false, cleanNote: trimmed };
}

/**
 * Formats an extra tip note for database persistence based on the Upaye toggle state.
 * Mirrors Flutter `ExtraTripDialog.formatUpayeNote`.
 */
export function formatUpayeNote(isUpaye: boolean, note?: string | null): string | null {
  const clean = (note ?? '').trim();
  if (!isUpaye) {
    return clean.length > 0 ? clean : null;
  }
  return clean.length > 0 ? `Upaye - ${clean}` : 'Upaye';
}

export function calculateMonthlySummary(logs: AttendanceLog[]): MonthlySummary {
  let totalPresentDays = 0;
  let totalReplacementDays = 0;
  let totalExtraIncome = 0;
  let totalExtraTips = 0;
  let totalAdvanceReceived = 0;
  let totalKm = 0;
  let totalDeductions = 0;

  for (const log of logs) {
    if (log.status === 'present') {
      totalPresentDays += 1;
    } else if (log.status === 'absent_replacement') {
      totalReplacementDays += 1;
      totalDeductions += getEffectiveReplacementCost(log);
    }

    totalExtraIncome += Number(log.extra_trip_income || 0);

    totalExtraTips += Number((log.extra_tip_amount ?? 0) || 0);
    totalAdvanceReceived += Number((log.advance_amount ?? 0) || 0);
    totalKm += Number((log.km_total ?? 0) || 0);
  }

  const grossIncome = totalPresentDays * DAILY_WAGE + totalExtraIncome;
  const netIncome = grossIncome - totalDeductions;

  return {
    totalPresentDays,
    totalReplacementDays,
    totalExtraIncome,
    totalExtraTips,
    totalAdvanceReceived,
    totalKm,
    grossIncome,
    totalDeductions,
    netIncome,
  };
}

export interface MonthlySettlement {
  id?: number;
  bs_year: number;
  bs_month_index: number;
  expected_amount: number;
  bank_received_amount: number;
  settlement_status: 'settled' | 'partial' | 'unsettled';
  payment_date?: string | null;
  note?: string | null;
}


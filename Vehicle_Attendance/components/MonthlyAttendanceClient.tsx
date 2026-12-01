"use client";

import { useMemo, useState, useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { AttendanceLog, AttendanceStatus, FuelBill } from "@/lib/attendance";
import {
  calculateMonthlySummary,
  calculateAlternatingAvgKm,
  resolveReplaceAvgKmLogs,
  getEffectiveReplacementCost,
  isAutoCalculatedReplaceKm,
  parseUpayeNote,
  formatUpayeNote,
  DAILY_WAGE,
  REPLACEMENT_DEDUCTION,
} from "@/lib/attendance";
import NepaliDate from "nepali-date-converter";
import jsPDF from "jspdf";
import autoTable from "jspdf-autotable";
import { LogoutButton } from "./LogoutButton";

const API_BASE = "/api/attendance"; // Next.js App Router API route
const FUEL_BILLS_API = "/api/fuel-bills";

const NEPALI_MONTHS = [
  "बैशाख",
  "जेष्ठ",
  "अषाढ",
  "श्रावण",
  "भाद्र",
  "आश्विन",
  "कार्तिक",
  "मंसिर",
  "पौष",
  "माघ",
  "फाल्गुन",
  "चैत्र",
];

const NEPALI_MONTHS_ENGLISH = [
  "Baisakh",
  "Jestha",
  "Ashadh",
  "Shrawan",
  "Bhadra",
  "Ashwin",
  "Kartik",
  "Mangsir",
  "Poush",
  "Magh",
  "Falgun",
  "Chaitra",
];

// Convert English numbers to Nepali numerals
function toNepaliNumber(num: number): string {
  const nepaliDigits = ['०', '१', '२', '३', '४', '५', '६', '७', '८', '९'];
  return String(num)
    .split('')
    .map(digit => nepaliDigits[parseInt(digit)])
    .join('');
}

function getCurrentMonthKey() {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  return `${year}-${month}`; // YYYY-MM
}

function formatDate(year: number, monthIndex: number, day: number): string {
  const y = String(year);
  const m = String(monthIndex + 1).padStart(2, "0");
  const d = String(day).padStart(2, "0");
  return `${y}-${m}-${d}`; // YYYY-MM-DD
}

async function fetchMonthAttendance(monthKey: string): Promise<AttendanceLog[]> {
  const res = await fetch(`${API_BASE}?month=${monthKey}`);
  if (!res.ok) {
    let message = "Failed to fetch attendance";
    try {
      const json = await res.json();
      if (json?.error) message = json.error as string;
    } catch {}
    throw new Error(message);
  }
  const json = await res.json();
  return (json.data as AttendanceLog[]) ?? [];
}

async function upsertAttendance(log: AttendanceLog): Promise<AttendanceLog> {
  const res = await fetch(API_BASE, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(log),
  });

  if (!res.ok) {
    let message = "Failed to save attendance";
    try {
      const json = await res.json();
      if (json?.error) message = json.error as string;
    } catch {}
    throw new Error(message);
  }
  const json = await res.json();
  return json.data as AttendanceLog;
}

async function deleteAttendance(log_date: string): Promise<void> {
  const res = await fetch(`${API_BASE}?log_date=${log_date}`, {
    method: "DELETE",
  });

  if (!res.ok) {
    let message = "Failed to delete attendance";
    try {
      const json = await res.json();
      if (json?.error) message = json.error as string;
    } catch {}
    throw new Error(message);
  }
}

async function fetchFuelBills(): Promise<FuelBill[]> {
  const res = await fetch(FUEL_BILLS_API);
  if (!res.ok) {
    let message = "Failed to fetch fuel bills";
    try {
      const json = await res.json();
      if (json?.error) message = json.error as string;
    } catch {}
    throw new Error(message);
  }
  const json = await res.json();
  return (json.data as FuelBill[]) ?? [];
}

async function createFuelBill(bill: Omit<FuelBill, 'id' | 'created_at'>): Promise<FuelBill> {
  const res = await fetch(FUEL_BILLS_API, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(bill),
  });

  if (!res.ok) {
    let message = "Failed to create fuel bill";
    try {
      const json = await res.json();
      if (json?.error) message = json.error as string;
    } catch {}
    throw new Error(message);
  }
  const json = await res.json();
  return json.data as FuelBill;
}

async function updateFuelBill(id: number, updates: { start_date?: string; end_date?: string }): Promise<FuelBill> {
  const res = await fetch(FUEL_BILLS_API, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ id, ...updates }),
  });

  if (!res.ok) {
    let message = "Failed to update fuel bill";
    try {
      const json = await res.json();
      if (json?.error) message = json.error as string;
    } catch {}
    throw new Error(message);
  }
  const json = await res.json();
  return json.data as FuelBill;
}

async function fetchLastBillDate(): Promise<string> {
  const res = await fetch(`${FUEL_BILLS_API}?type=last-date`);
  if (!res.ok) {
    let message = "Failed to fetch last bill date";
    try {
      const json = await res.json();
      if (json?.error) message = json.error as string;
    } catch {}
    throw new Error(message);
  }
  const json = await res.json();
  return json.data?.last_bill_date || "2026-01-15";
}

async function updateLastBillDate(last_bill_date: string): Promise<void> {
  const res = await fetch(FUEL_BILLS_API, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ last_bill_date }),
  });

  if (!res.ok) {
    let message = "Failed to update last bill date";
    try {
      const json = await res.json();
      if (json?.error) message = json.error as string;
    } catch {}
    throw new Error(message);
  }
}

interface DayCardProps {
  dateLabel: string;
  nepaliDateLabel: string;
  log: AttendanceLog & { isUnselected?: boolean };
  onChangeStatus: (status: AttendanceStatus) => void;
  onChangeExtra: (extra: number) => void;
  onOpenTip: () => void;
  onOpenKm: () => void;
  onOpenReplaceCost: () => void;
  isSaving: boolean;
  isToday?: boolean;
  hasMissingData?: boolean;
}

function DayCard({
  dateLabel,
  nepaliDateLabel,
  log,
  onChangeStatus,
  onChangeExtra,
  onOpenTip,
  onOpenKm,
  onOpenReplaceCost,
  isSaving,
  isToday = false,
  hasMissingData = false,
}: DayCardProps) {
  const isPresent = log.status === "present";
  const isAbsentHoliday = log.status === "absent_holiday";
  const isAbsentReplacement = log.status === "absent_replacement";
  const isUnselected = log.isUnselected === true;

   const badgeLabel = isUnselected
     ? "—"
     : isPresent
     ? "Present"
     : isAbsentHoliday
     ? "Holiday"
     : "Replace";

   const badgeClass = isUnselected
     ? "bg-gray-100 text-gray-400 border border-gray-300"
     : isPresent
     ? "bg-green-600 text-white"
     : isAbsentHoliday
     ? "bg-red-600 text-white"
     : "bg-orange-600 text-white";

  // Determine border class based on missing data or today
  let borderClass = 'border';
  if (hasMissingData) {
    borderClass = 'border-2 border-red-500';
  } else if (isToday) {
    borderClass = 'border-2 border-blue-300';
  }

  // Determine background class
  let bgClass = 'bg-white';
  if (hasMissingData) {
    bgClass = 'bg-red-50';
  } else if (isToday) {
    bgClass = 'bg-blue-50';
  }

  return (
    <div className={`${borderClass} rounded-lg p-1.5 sm:p-2 flex flex-col justify-between shadow-sm min-h-[110px] ${bgClass}`}>
      <div className="flex items-center justify-between mb-1 gap-1">
        <div className="flex flex-col">
          <span className="text-xs sm:text-sm font-semibold text-gray-800 font-mukta">{nepaliDateLabel}</span>
          <span className="text-[9px] text-gray-500 leading-tight">{dateLabel}</span>
        </div>
        <span
          className={`px-1.5 py-0.5 rounded-full text-[9px] sm:text-[10px] font-semibold whitespace-nowrap ${badgeClass}`}
        >
          {badgeLabel}
        </span>
      </div>

      <div className="flex justify-between gap-1 mb-1">
        <button
          type="button"
          onClick={() => onChangeStatus("present")}
          className={`flex-1 text-[11px] py-1 rounded border transition-colors ${
            isPresent && !isUnselected
              ? "bg-green-600 text-white border-green-600"
              : "bg-white text-gray-700 border-gray-300 hover:bg-gray-50"
          }`}
        >
          P
        </button>
        <button
          type="button"
          onClick={() => onChangeStatus("absent_holiday")}
          className={`flex-1 text-[11px] py-1 rounded border transition-colors ${
            isAbsentHoliday && !isUnselected
              ? "bg-red-600 text-white border-red-600"
              : "bg-white text-gray-700 border-gray-300 hover:bg-gray-50"
          }`}
        >
          H
        </button>
        <button
          type="button"
          onClick={() => onChangeStatus("absent_replacement")}
          className={`flex-1 text-[11px] py-1 rounded border transition-colors ${
            isAbsentReplacement && !isUnselected
              ? "bg-orange-600 text-white border-orange-600"
              : "bg-white text-gray-700 border-gray-300 hover:bg-gray-50"
          }`}
        >
          R
        </button>
      </div>

      {hasMissingData ? (
        <p className="mt-1 text-[10px] text-red-600 leading-snug font-semibold">
          ⚠️ Missing: {isUnselected ? 'Status' : !log.km_total ? 'KM entry' : 'Data'}
        </p>
      ) : isPresent && !isUnselected ? (
        <p className="mt-1 text-[10px] text-green-600 leading-snug font-medium">
          ✓ Marked present (Rs. 1,200)
        </p>
      ) : !isUnselected ? (
        isAbsentHoliday ? (
          <p className="mt-1 text-[10px] text-gray-500 leading-snug">
            Route holiday (no pay, no deduction)
          </p>
        ) : (
          <button
            type="button"
            onClick={onOpenReplaceCost}
            title="Click to edit replacement price for this date"
            className="mt-1 text-left text-[10px] font-medium text-orange-700 hover:text-orange-900 underline decoration-dotted leading-snug cursor-pointer"
          >
            Replacement sent (- Rs. {getEffectiveReplacementCost(log).toLocaleString()}) ✎
          </button>
        )
      ) : (
        <p className="mt-1 text-[10px] text-gray-400 leading-snug italic">
          No status selected
        </p>
      )}

      <div className="mt-1 flex flex-wrap justify-between gap-1">
        <button
          type="button"
          onClick={onOpenTip}
          className="flex-1 min-w-[40px] rounded-full border border-blue-500 px-1.5 py-0.5 text-[9px] sm:text-[10px] font-medium text-blue-600 hover:bg-blue-50 text-center"
        >
          Extra Tip
        </button>
        <button
          type="button"
          onClick={onOpenKm}
          className={`flex-1 min-w-[40px] rounded-full border px-1.5 py-0.5 text-[9px] sm:text-[10px] font-medium text-center ${
            isAutoCalculatedReplaceKm(log)
              ? "border-red-400 bg-red-100 text-red-700 hover:bg-red-200 font-semibold"
              : "border-purple-500 text-purple-600 hover:bg-purple-50"
          }`}
        >
          {log.km_total && log.km_total > 0
            ? isAutoCalculatedReplaceKm(log)
              ? `${log.km_total} Km (Avg)`
              : `${log.km_total} Km`
            : 'KM'}
        </button>
      </div>

      {isSaving && (
        <span className="mt-1 text-[10px] text-gray-400 self-end">Saving…</span>
      )}
    </div>
  );
}

// Helper function to get current Nepali date
function getCurrentNepaliDate() {
  const nd = new NepaliDate();
  return { year: nd.getYear(), month: nd.getMonth() };
}

export function MonthlyAttendanceClient() {
  const queryClient = useQueryClient();
  
  // Initialize with current Nepali date
  const [currentNepaliYear, setCurrentNepaliYear] = useState(() => getCurrentNepaliDate().year);
  const [currentNepaliMonth, setCurrentNepaliMonth] = useState(() => getCurrentNepaliDate().month);

  const [tipModal, setTipModal] = useState<{
    log_date: string;
    note: string;
    amount: string;
    isUpaye: boolean;
  } | null>(null);

  const [kmModal, setKmModal] = useState<{
    log_date: string;
    km_start: string;
    km_end: string;
  } | null>(null);

  const [replaceCostModal, setReplaceCostModal] = useState<{
    log_date: string;
    cost: string;
  } | null>(null);

  const [fuelBillModal, setFuelBillModal] = useState<{
    start_date: string;
    end_date: string;
    actual_liters: string;
  } | null>(null);

  const [showKmListModal, setShowKmListModal] = useState(false);

  const [isEditingStartDate, setIsEditingStartDate] = useState(false);
  const [isEditingLastBillDate, setIsEditingLastBillDate] = useState(false);
  const [tempLastBillDate, setTempLastBillDate] = useState("");

  const [toast, setToast] = useState({
    message: '',
    nepaliMessage: '',
    show: false,
  });

  const showToast = (message: string, nepaliMessage: string) => {
    setToast({ message, nepaliMessage, show: true });
    setTimeout(() => {
      setToast({ message: '', nepaliMessage: '', show: false });
    }, 4000);
  };

  // Get number of days in current Nepali month by finding when the month changes
  const daysInNepaliMonth = useMemo(() => {
    // Try different day counts (Nepali months have 29-32 days)
    for (let day = 32; day >= 29; day--) {
      try {
        const testDate = new NepaliDate(currentNepaliYear, currentNepaliMonth, day);
        if (testDate.getMonth() === currentNepaliMonth) {
          return day;
        }
      } catch {
        continue;
      }
    }
    return 30; // fallback
  }, [currentNepaliYear, currentNepaliMonth]);

  // Generate a unique key for querying (we'll fetch all logs for this Nepali month)
  const nepaliMonthKey = `${currentNepaliYear}-${String(currentNepaliMonth + 1).padStart(2, "0")}`;

  const { data: serverLogs = [], isLoading } = useQuery({
    queryKey: ["attendance", nepaliMonthKey, daysInNepaliMonth],
    queryFn: async () => {
      // Fetch logs for all dates in this Nepali month
      // Convert first and last day of Nepali month to AD to get date range
      const firstNepaliDay = new NepaliDate(currentNepaliYear, currentNepaliMonth, 1);
      const lastNepaliDay = new NepaliDate(currentNepaliYear, currentNepaliMonth, daysInNepaliMonth);
      
      const firstAD = firstNepaliDay.toJsDate();
      const lastAD = lastNepaliDay.toJsDate();
      
      const startMonth = `${firstAD.getFullYear()}-${String(firstAD.getMonth() + 1).padStart(2, "0")}`;
      const endMonth = `${lastAD.getFullYear()}-${String(lastAD.getMonth() + 1).padStart(2, "0")}`;
      
      // Fetch logs for both months if Nepali month spans across two English months
      const logs: AttendanceLog[] = [];
      const months = new Set([startMonth, endMonth]);
      
      for (const month of months) {
        const res = await fetch(`${API_BASE}?month=${month}`);
        if (res.ok) {
          const json = await res.json();
          logs.push(...(json.data as AttendanceLog[] ?? []));
        }
      }
      
      return logs;
    },
    staleTime: 30000, // Cache for 30 seconds
    refetchOnWindowFocus: false, // Don't refetch on window focus
  });

  // Fetch fuel bills
  const { data: fuelBills = [] } = useQuery({
    queryKey: ["fuelBills"],
    queryFn: fetchFuelBills,
    staleTime: 30000,
  });

  // Fetch last bill date from dedicated table
  const { data: lastBillDateFromDB } = useQuery({
    queryKey: ["lastBillDate"],
    queryFn: fetchLastBillDate,
    staleTime: 30000,
  });

  const mutation = useMutation({
    mutationFn: upsertAttendance,
    onMutate: async (newLog: AttendanceLog) => {
      await queryClient.cancelQueries({ queryKey: ["attendance", nepaliMonthKey, daysInNepaliMonth] });
      const previous =
        (queryClient.getQueryData<AttendanceLog[]>(["attendance", nepaliMonthKey, daysInNepaliMonth]) ?? []);

      const updated = [
        ...previous.filter((l) => l.log_date !== newLog.log_date),
        newLog,
      ];

      queryClient.setQueryData(["attendance", nepaliMonthKey, daysInNepaliMonth], updated);

      return { previous };
    },
    onError: (err, _newLog, context) => {
      if (context?.previous) {
        queryClient.setQueryData(["attendance", nepaliMonthKey, daysInNepaliMonth], context.previous);
      }
      const message = err instanceof Error ? err.message : "Failed to save attendance";
      showToast(`Save failed: ${message}`, 'सेभ गर्दा समस्या आयो');
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["attendance", nepaliMonthKey, daysInNepaliMonth] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: deleteAttendance,
    onMutate: async (log_date: string) => {
      await queryClient.cancelQueries({ queryKey: ["attendance", nepaliMonthKey, daysInNepaliMonth] });
      const previous =
        (queryClient.getQueryData<AttendanceLog[]>(["attendance", nepaliMonthKey, daysInNepaliMonth]) ?? []);

      const updated = previous.filter((l) => l.log_date !== log_date);

      queryClient.setQueryData(["attendance", nepaliMonthKey, daysInNepaliMonth], updated);

      return { previous };
    },
    onError: (err, _log_date, context) => {
      if (context?.previous) {
        queryClient.setQueryData(["attendance", nepaliMonthKey, daysInNepaliMonth], context.previous);
      }
      const message = err instanceof Error ? err.message : "Failed to delete attendance";
      showToast(`Delete failed: ${message}`, 'मेट्दा समस्या आयो');
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["attendance", nepaliMonthKey, daysInNepaliMonth] });
    },
  });

  const fuelBillMutation = useMutation({
    mutationFn: createFuelBill,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["fuelBills"] });
    },
    onError: (err) => {
      const message = err instanceof Error ? err.message : "Failed to create fuel bill";
      showToast(`Fuel bill failed: ${message}`, 'फ्युल बिल बनाउन समस्या आयो');
    },
  });

  const updateFuelBillMutation = useMutation({
    mutationFn: ({ id, updates }: { id: number; updates: { start_date?: string; end_date?: string } }) => 
      updateFuelBill(id, updates),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["fuelBills"] });
      queryClient.invalidateQueries({ queryKey: ["lastBillDate"] });
      setIsEditingLastBillDate(false);
    },
    onError: (err) => {
      const message = err instanceof Error ? err.message : "Failed to update fuel bill";
      showToast(`Update failed: ${message}`, 'अपडेट गर्दा समस्या आयो');
    },
  });

  const updateLastBillDateMutation = useMutation({
    mutationFn: updateLastBillDate,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["lastBillDate"] });
      queryClient.invalidateQueries({ queryKey: ["fuelBills"] });
      setIsEditingLastBillDate(false);
      showToast('Last bill date updated successfully', 'पछिल्लो बिल मिति अपडेट भयो');
    },
    onError: (err) => {
      const message = err instanceof Error ? err.message : "Failed to update last bill date";
      showToast(`Update failed: ${message}`, 'अपडेट गर्दा समस्या आयो');
    },
  });



  // Build logs for each Nepali day of the month
  const fullMonthLogs: (AttendanceLog & { isUnselected?: boolean })[] = useMemo(() => {
    const byDate = new Map(serverLogs.map((l) => [l.log_date, l] as const));
    const result: (AttendanceLog & { isUnselected?: boolean })[] = [];

    for (let nepaliDay = 1; nepaliDay <= daysInNepaliMonth; nepaliDay++) {
      // Convert Nepali date to AD
      const nepaliDateObj = new NepaliDate(currentNepaliYear, currentNepaliMonth, nepaliDay);
      const adDate = nepaliDateObj.toJsDate();
      const dateStr = formatDate(adDate.getFullYear(), adDate.getMonth(), adDate.getDate());
      
      const existing = byDate.get(dateStr);
      if (existing) {
        // If record exists in database, it's user-selected (NOT unselected)
        result.push({
          ...existing,
          isUnselected: false,
        });
      } else {
        // If record doesn't exist in database, it's truly unselected
        result.push({
          log_date: dateStr,
          status: "absent_holiday" as AttendanceStatus,
          extra_trip_income: 0,
          extra_tip_amount: 0,
          extra_tip_note: null,
          isUnselected: true,
        });
      }
    }

    return resolveReplaceAvgKmLogs(result);
  }, [serverLogs, daysInNepaliMonth, currentNepaliYear, currentNepaliMonth]);

  const summary = useMemo(
    () => calculateMonthlySummary(fullMonthLogs),
    [fullMonthLogs]
  );

  const tipsList = useMemo(() => {
    return fullMonthLogs
      .filter((log) => log.extra_tip_amount && log.extra_tip_amount > 0)
      .map((log) => ({
        date: log.log_date,
        note: log.extra_tip_note || "No destination",
        amount: log.extra_tip_amount || 0,
      }));
  }, [fullMonthLogs]);

  const kmList = useMemo(() => {
    return fullMonthLogs
      .filter((log) => log.km_total && log.km_total > 0)
      .map((log) => ({
        date: log.log_date,
        km_start: log.km_start || 0,
        km_end: log.km_end || 0,
        km_total: log.km_total || 0,
        isAutoReplaceAvg: isAutoCalculatedReplaceKm(log),
      }));
  }, [fullMonthLogs]);

  // Build a calendar-style grid: Sunday first, with leading/trailing blanks.
  // Get the day of week for the first day of the Nepali month
  const { firstDayOfWeek, calendarCells } = useMemo(() => {
    const firstNepaliDayOfMonth = new NepaliDate(currentNepaliYear, currentNepaliMonth, 1);
    const firstADDate = firstNepaliDayOfMonth.toJsDate();
    const firstDay = firstADDate.getDay(); // 0 (Sun) - 6 (Sat)

    const cells: ((AttendanceLog & { isUnselected?: boolean }) | null)[] = [];

    // Leading empty cells before the 1st day of the month
    for (let i = 0; i < firstDay; i++) {
      cells.push(null);
    }

    // Actual days of the month
    for (const log of fullMonthLogs) {
      cells.push(log);
    }

    // Trailing empty cells to complete the last week row
    while (cells.length % 7 !== 0) {
      cells.push(null);
    }

    return { firstDayOfWeek: firstDay, calendarCells: cells };
  }, [fullMonthLogs, currentNepaliYear, currentNepaliMonth]);

  const handleStatusChange = (log_date: string, status: AttendanceStatus) => {
    // Check if the date is in the future
    const selectedDate = new Date(log_date);
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    selectedDate.setHours(0, 0, 0, 0);
    
    if (selectedDate > today) {
      showToast(
        'You cannot mark attendance for future dates',
        'भविष्यको मिति चयन गर्न सकिँदैन'
      );
      return;
    }
    
    const current = fullMonthLogs.find((l) => l.log_date === log_date);
    if (!current) {
      console.error('Could not find log for date:', log_date);
      return;
    }
    
    // Once ticked, a status button cannot be unticked (prevents accidental deletion of attendance & KM)
    if (!current.isUnselected && current.status === status) {
      return;
    }
    
    // Create clean log entry without isUnselected flag
    const { isUnselected, ...cleanLog } = current;
    let nextKmStart = cleanLog.km_start ?? null;
    let nextKmEnd = cleanLog.km_end ?? null;
    let nextKmTotal = cleanLog.km_total ?? null;
    let nextReplacementCost = cleanLog.replacement_cost ?? null;

    if (status === 'absent_replacement') {
      if (nextReplacementCost == null) {
        nextReplacementCost = REPLACEMENT_DEDUCTION;
      }
      if (!nextKmTotal || nextKmTotal <= 0) {
        const avgKm = calculateAlternatingAvgKm(fullMonthLogs, log_date);
        if (avgKm != null && avgKm > 0) {
          nextKmStart = null;
          nextKmEnd = null;
          nextKmTotal = avgKm;
          showToast(
            `Auto-calculated Replace KM: ${avgKm} km (alternating-day average)`,
            `सट्टा दिनको औसत कि.मि.: ${avgKm} km थपियो`
          );
        }
      }
    } else {
      nextReplacementCost = null;
      if (isAutoCalculatedReplaceKm(current)) {
        nextKmTotal = null;
      }
    }

    mutation.mutate({
      ...cleanLog,
      status,
      extra_trip_income: current.extra_trip_income ?? 0,
      km_start: nextKmStart,
      km_end: nextKmEnd,
      km_total: nextKmTotal,
      replacement_cost: nextReplacementCost,
    });
  };

  const handleOpenReplaceCost = (log: AttendanceLog) => {
    setReplaceCostModal({
      log_date: log.log_date,
      cost: String(getEffectiveReplacementCost(log)),
    });
  };

  const handleSaveReplaceCost = () => {
    if (!replaceCostModal) return;
    const parsed = Number(replaceCostModal.cost);
    if (Number.isNaN(parsed) || parsed < 0) {
      showToast(
        'Please enter a valid replacement price',
        'कृपया सही रकम राख्नुहोस्'
      );
      return;
    }
    const current = fullMonthLogs.find((l) => l.log_date === replaceCostModal.log_date);
    if (!current) return;
    const { isUnselected, ...cleanLog } = current;
    mutation.mutate({
      ...cleanLog,
      status: 'absent_replacement',
      replacement_cost: Math.round(parsed),
    });
    setReplaceCostModal(null);
  };

  const handleExtraChange = (log_date: string, extra: number) => {
    const current = fullMonthLogs.find((l) => l.log_date === log_date)!;
    const { isUnselected, ...cleanLog } = current;
    mutation.mutate({
      ...cleanLog,
      extra_trip_income: extra,
    });
  };

  const handleOpenTip = (log: AttendanceLog) => {
    // Check if the date is in the future
    const selectedDate = new Date(log.log_date);
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    selectedDate.setHours(0, 0, 0, 0);
    
    if (selectedDate > today) {
      showToast(
        'You cannot add tips for future dates',
        'भविष्यको मिति चयन गर्न सकिँदैन'
      );
      return;
    }
    
    const parsed = parseUpayeNote(log.extra_tip_note);
    setTipModal({
      log_date: log.log_date,
      note: parsed.cleanNote,
      amount:
        log.extra_tip_amount != null && !Number.isNaN(log.extra_tip_amount)
          ? String(log.extra_tip_amount)
          : "",
      isUpaye: parsed.isUpaye,
    });
  };

  const handleTipSubmit = () => {
    if (!tipModal) return;
    const current = fullMonthLogs.find((l) => l.log_date === tipModal.log_date)!;
    const { isUnselected, ...cleanLog } = current;
    const formattedNote = formatUpayeNote(tipModal.isUpaye, tipModal.note);
    const amountVal = tipModal.amount ? Number(tipModal.amount) : 0;
    mutation.mutate({
      ...cleanLog,
      extra_tip_amount: amountVal,
      extra_tip_note: formattedNote,
      extra_trip_income: amountVal,
    });
    setTipModal(null);
  };

  const handleTipCancel = () => {
    setTipModal(null);
  };

  const isFutureDateStr = (dateStr: string) => {
    const selectedDate = new Date(dateStr);
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    selectedDate.setHours(0, 0, 0, 0);
    return selectedDate > today;
  };

  const handleOpenKm = (log: AttendanceLog) => {
    // Check if the date is in the future
    if (isFutureDateStr(log.log_date)) {
      showToast(
        'You cannot add KM for future dates',
        'भविष्यको मिति चयन गर्न सकिँदैन'
      );
      return;
    }
    
    setKmModal({
      log_date: log.log_date,
      km_start: log.km_start != null && !Number.isNaN(log.km_start)
        ? String(log.km_start)
        : "",
      km_end: log.km_end != null && !Number.isNaN(log.km_end)
        ? String(log.km_end)
        : "",
    });
  };

  const handleKmNavigate = (direction: -1 | 1) => {
    if (!kmModal) return;

    const currentIndex = fullMonthLogs.findIndex((l) => l.log_date === kmModal.log_date);
    if (currentIndex === -1) return;

    const targetIndex = currentIndex + direction;
    if (targetIndex < 0 || targetIndex >= fullMonthLogs.length) return;

    const targetLog = fullMonthLogs[targetIndex];
    if (isFutureDateStr(targetLog.log_date)) return;

    // Auto-save current date's KM if modified
    const current = fullMonthLogs[currentIndex];
    const prevStartStr =
      current.km_start != null && !Number.isNaN(current.km_start)
        ? String(current.km_start)
        : "";
    const prevEndStr =
      current.km_end != null && !Number.isNaN(current.km_end)
        ? String(current.km_end)
        : "";

    const hasChanged =
      kmModal.km_start !== prevStartStr || kmModal.km_end !== prevEndStr;

    if (hasChanged) {
      const hasStart = kmModal.km_start.trim() !== "";
      const hasEnd = kmModal.km_end.trim() !== "";

      if (hasStart !== hasEnd) {
        showToast(
          'Please enter both Starting and Ending KM',
          'सुरु र अन्तिम दुवै किलोमिटर भर्नुहोस्'
        );
        return;
      }

      const startKm = hasStart ? Number(kmModal.km_start) : 0;
      const endKm = hasEnd ? Number(kmModal.km_end) : 0;

      if (hasStart && hasEnd && endKm < startKm) {
        showToast(
          'Ending KM cannot be less than Starting KM',
          'अन्तिम किलोमिटर सुरुभन्दा कम हुन सक्दैन'
        );
        return;
      }

      const totalKm = endKm > startKm ? endKm - startKm : 0;
      const { isUnselected, ...cleanLog } = current;
      mutation.mutate({
        ...cleanLog,
        km_start: startKm || null,
        km_end: endKm || null,
        km_total: totalKm || null,
      });
    }

    setKmModal({
      log_date: targetLog.log_date,
      km_start:
        targetLog.km_start != null && !Number.isNaN(targetLog.km_start)
          ? String(targetLog.km_start)
          : "",
      km_end:
        targetLog.km_end != null && !Number.isNaN(targetLog.km_end)
          ? String(targetLog.km_end)
          : "",
    });
  };

  const handleKmSubmit = () => {
    if (!kmModal) return;

    const hasStart = kmModal.km_start.trim() !== "";
    const hasEnd = kmModal.km_end.trim() !== "";

    if (hasStart !== hasEnd) {
      showToast(
        'Please enter both Starting and Ending KM',
        'सुरु र अन्तिम दुवै किलोमिटर भर्नुहोस्'
      );
      return;
    }

    const startKm = hasStart ? Number(kmModal.km_start) : 0;
    const endKm = hasEnd ? Number(kmModal.km_end) : 0;

    if (hasStart && hasEnd && endKm < startKm) {
      showToast(
        'Ending KM cannot be less than Starting KM',
        'अन्तिम किलोमिटर सुरुभन्दा कम हुन सक्दैन'
      );
      return;
    }

    const totalKm = endKm > startKm ? endKm - startKm : 0;
    
    const current = fullMonthLogs.find((l) => l.log_date === kmModal.log_date)!;
    const { isUnselected, ...cleanLog } = current;
    mutation.mutate({
      ...cleanLog,
      km_start: startKm || null,
      km_end: endKm || null,
      km_total: totalKm || null,
    });
    setKmModal(null);
  };

  const handleKmCancel = () => {
    setKmModal(null);
  };

  const handleOpenFuelBill = () => {
    // Get the last bill's end_date or default to "2026-01-15"
    const lastBillEndDate = fuelBills.length > 0 ? fuelBills[0].end_date : "2026-01-15";
    
    // Set temp last bill date for editing
    setTempLastBillDate(lastBillEndDate);
    
    // Calculate next day after last bill
    const lastDate = new Date(lastBillEndDate);
    lastDate.setDate(lastDate.getDate() + 1);
    const startDate = lastDate.toISOString().slice(0, 10);
    
    // Default end date is today
    const today = new Date();
    const endDate = today.toISOString().slice(0, 10);
    
    setFuelBillModal({
      start_date: startDate,
      end_date: endDate,
      actual_liters: "",
    });
  };

  const handleFuelBillSubmit = () => {
    if (!fuelBillModal) return;
    
    // Calculate total KM between start and end dates
    const start = new Date(fuelBillModal.start_date);
    const end = new Date(fuelBillModal.end_date);
    
    let totalKm = 0;
    fullMonthLogs.forEach(log => {
      const logDate = new Date(log.log_date);
      if (logDate >= start && logDate <= end && log.km_total) {
        totalKm += log.km_total;
      }
    });
    
    // Also check other months if needed
    // For now, we'll need to fetch all attendance logs in the date range
    // Let's calculate expected liters
    const expectedLiters = totalKm / 7.5;
    
    fuelBillMutation.mutate({
      start_date: fuelBillModal.start_date,
      end_date: fuelBillModal.end_date,
      total_km: totalKm,
      expected_liters: Number(expectedLiters.toFixed(2)),
      actual_liters: fuelBillModal.actual_liters ? Number(fuelBillModal.actual_liters) : null,
    });
    
    setFuelBillModal(null);
    setIsEditingStartDate(false);
    setIsEditingLastBillDate(false);
  };

  const handleFuelBillCancel = () => {
    setFuelBillModal(null);
    setIsEditingStartDate(false);
    setIsEditingLastBillDate(false);
  };

  const handleUpdateLastBillDate = () => {
    if (!tempLastBillDate) return;
    
    // Update the last bill date in the dedicated table
    updateLastBillDateMutation.mutate(tempLastBillDate);
  };

  // Calculate KM for fuel bill modal - recalculates when dates change
  const fuelBillCalculatedKm = useMemo(() => {
    if (!fuelBillModal) return { totalKm: 0, expectedLiters: 0 };
    
    const start = new Date(fuelBillModal.start_date);
    const end = new Date(fuelBillModal.end_date);
    
    let totalKm = 0;
    fullMonthLogs.forEach(log => {
      const logDate = new Date(log.log_date);
      if (logDate >= start && logDate <= end && log.km_total) {
        totalKm += log.km_total;
      }
    });
    
    const expectedLiters = totalKm / 7.5;
    
    return {
      totalKm,
      expectedLiters: Number(expectedLiters.toFixed(2)),
    };
  }, [fuelBillModal, fullMonthLogs]);

  // Auto-update start date when last bill date changes
  useEffect(() => {
    if (fuelBillModal && tempLastBillDate) {
      const lastDate = new Date(tempLastBillDate);
      lastDate.setDate(lastDate.getDate() + 1);
      const newStartDate = lastDate.toISOString().slice(0, 10);
      
      if (newStartDate !== fuelBillModal.start_date) {
        setFuelBillModal(prev => prev ? { ...prev, start_date: newStartDate } : prev);
      }
    }
  }, [tempLastBillDate, fuelBillModal]);

  // Sync tempLastBillDate with database when last bill date is fetched
  useEffect(() => {
    if (lastBillDateFromDB && !isEditingLastBillDate) {
      if (lastBillDateFromDB !== tempLastBillDate) {
        setTempLastBillDate(lastBillDateFromDB);
      }
    }
  }, [lastBillDateFromDB, isEditingLastBillDate, tempLastBillDate]);

  const handleDownloadPDF = () => {
    try {
      const doc = new jsPDF();
      const pageWidth = doc.internal.pageSize.getWidth();
      
      // Add title - centered
      doc.setFontSize(18);
      doc.setFont("helvetica", "bold");
      doc.text("Monthly Details Sheet", pageWidth / 2, 15, { align: "center" });
      
      // Add Nepali month and year - centered
      doc.setFontSize(14);
      doc.setFont("helvetica", "normal");
      const nepaliMonthNameEnglish = NEPALI_MONTHS_ENGLISH[currentNepaliMonth];
      const monthYearText = nepaliMonthNameEnglish + " " + String(currentNepaliYear);
      doc.text(monthYearText, pageWidth / 2, 24, { align: "center" });
      
      // Vehicle number
      doc.setFontSize(11);
      doc.text("Ga 2 Pa 4066", pageWidth / 2, 31, { align: "center" });
      
      let yPos = 42;
      
      // Filter only up to today's date
      const todayDate = new Date();
      todayDate.setHours(0, 0, 0, 0);
      
      const logsUpToToday = fullMonthLogs.filter(log => {
        if (log.isUnselected) return false;
        const logDate = new Date(log.log_date);
        logDate.setHours(0, 0, 0, 0);
        return logDate <= todayDate;
      });
      
      // Calculate summary
      const summaryUpToToday = calculateMonthlySummary(logsUpToToday);
      
      // Group dates by status
      const presentDates: number[] = [];
      const absentDates: number[] = [];
      const replaceDates: number[] = [];
      const tipDates: number[] = [];
      
      logsUpToToday.forEach(log => {
        const adDate = new Date(log.log_date);
        const nepaliDate = new NepaliDate(adDate);
        const nepaliDay = nepaliDate.getDate();
        
        if (log.status === "present") {
          presentDates.push(nepaliDay);
        } else if (log.status === "absent_holiday") {
          absentDates.push(nepaliDay);
        } else if (log.status === "absent_replacement") {
          replaceDates.push(nepaliDay);
        }
        
        if ((log.extra_tip_amount && log.extra_tip_amount > 0) || (log.extra_trip_income && log.extra_trip_income > 0)) {
          if (!tipDates.includes(nepaliDay)) tipDates.push(nepaliDay);
        }
      });
      
      // Sort dates
      presentDates.sort((a, b) => a - b);
      absentDates.sort((a, b) => a - b);
      replaceDates.sort((a, b) => a - b);
      tipDates.sort((a, b) => a - b);
      
      // Date Lists Section
      doc.setFontSize(10);
      doc.setFont("helvetica", "normal");
      
      // Present Days
      const presentDatesStr = presentDates.length > 0 ? presentDates.join(", ") : "None";
      const presentText = "Total Present Days = " + presentDatesStr + " (Total Days: " + String(presentDates.length) + ")";
      const presentLines = doc.splitTextToSize(presentText, pageWidth - 28);
      doc.text(presentLines, 14, yPos);
      yPos += presentLines.length * 5;
      
      // Absent Days
      const absentDatesStr = absentDates.length > 0 ? absentDates.join(", ") : "None";
      const absentText = "Absent = " + absentDatesStr + " (" + String(absentDates.length) + ")";
      const absentLines = doc.splitTextToSize(absentText, pageWidth - 28);
      doc.text(absentLines, 14, yPos);
      yPos += absentLines.length * 5;
      
      // Replace Days
      const replaceDatesStr = replaceDates.length > 0 ? replaceDates.join(", ") : "None";
      const replaceText = "Replace = " + replaceDatesStr + " (" + String(replaceDates.length) + ")";
      const replaceLines = doc.splitTextToSize(replaceText, pageWidth - 28);
      doc.text(replaceLines, 14, yPos);
      yPos += replaceLines.length * 5;
      
      // Extra Tips Days
      const tipDatesStr = tipDates.length > 0 ? tipDates.join(", ") : "None";
      const tipsText = "Extra tips = " + tipDatesStr;
      const tipsLines = doc.splitTextToSize(tipsText, pageWidth - 28);
      doc.text(tipsLines, 14, yPos);
      yPos += tipsLines.length * 5 + 8;
      
      // Earning Sheet Title
      doc.setFont("helvetica", "bold");
      doc.setFontSize(12);
      doc.text("Earning Sheet", 14, yPos);
      yPos += 8;
      
      // Create Earning Table with formulas
      const presentIncome = summaryUpToToday.totalPresentDays * DAILY_WAGE;
      const presentFormula = String(summaryUpToToday.totalPresentDays) + " × " + String(DAILY_WAGE);
      const replaceLogsUpToToday = logsUpToToday.filter(log => log.status === 'absent_replacement');
      const hasCustomReplaceCost = replaceLogsUpToToday.some(
        log => getEffectiveReplacementCost(log) !== REPLACEMENT_DEDUCTION
      );
      const replaceFormula = replaceLogsUpToToday.length === 0
        ? "0 × " + String(REPLACEMENT_DEDUCTION)
        : hasCustomReplaceCost
        ? replaceLogsUpToToday.map(l => String(getEffectiveReplacementCost(l))).join(" + ")
        : String(summaryUpToToday.totalReplacementDays) + " × " + String(REPLACEMENT_DEDUCTION);
      const totalEarning = presentIncome - summaryUpToToday.totalDeductions;
      
      // Count total holiday days from logs
      const totalHolidayDays = logsUpToToday.filter(log => log.status === 'absent_holiday').length;
      
      const tableData = [
        [
          'Present Days',
          String(summaryUpToToday.totalPresentDays),
          presentFormula,
          'Rs ' + String(presentIncome)
        ],
        [
          'Absent Days',
          String(totalHolidayDays),
          '-',
          '-'
        ],
        [
          'Replace Days',
          String(summaryUpToToday.totalReplacementDays),
          replaceFormula,
          'Rs ' + String(summaryUpToToday.totalDeductions)
        ],
        [
          '',
          '',
          'Total Earning',
          'Rs ' + String(totalEarning)
        ]
      ];
      
      autoTable(doc, {
        startY: yPos,
        head: [['', 'Total Days', 'Earning', 'Total']],
        body: tableData,
        theme: 'grid',
        styles: { 
          fontSize: 10,
          cellPadding: 3,
          halign: 'center'
        },
        headStyles: { 
          fillColor: [59, 130, 246],
          textColor: 255,
          fontStyle: 'bold'
        },
        bodyStyles: {
          lineWidth: 0.5,
          lineColor: [0, 0, 0]
        },
        columnStyles: {
          0: { halign: 'left', cellWidth: 40 },
          1: { halign: 'center', cellWidth: 30 },
          2: { halign: 'left', cellWidth: 50 },
          3: { halign: 'right', cellWidth: 40 }
        },
        alternateRowStyles: { fillColor: [245, 245, 245] }
      });
      
      // Get position after table
      const tableEndY = (doc as any).lastAutoTable.finalY || yPos;
      yPos = tableEndY + 12;
      
      // Separate Upaye vs Solo Extra Tips and Advances (exact match with Mobile App)
      const tipsData = logsUpToToday.filter(
        (log) => (log.extra_tip_amount ?? log.extra_trip_income ?? 0) > 0
      );

      let upayeTipIncome = 0;
      let soloTipIncome = 0;
      let totalAdvanceReceived = 0;

      for (const log of logsUpToToday) {
        const tip = log.extra_tip_amount ?? log.extra_trip_income ?? 0;
        if (tip > 0) {
          const parsed = parseUpayeNote(log.extra_tip_note);
          if (parsed.isUpaye) {
            upayeTipIncome += tip;
          } else {
            soloTipIncome += tip;
          }
        }
        if (log.advance_amount && log.advance_amount > 0) {
          totalAdvanceReceived += log.advance_amount;
        }
      }

      // Final calculation note
      doc.setFont("helvetica", "normal");
      doc.setFontSize(9);
      doc.text("Calculated by earning from total present days - Replace Days", 14, yPos);
      yPos += 10;

      // Final Settlement Section (exact match with Mobile App PDF)
      doc.setFont("helvetica", "bold");
      doc.setFontSize(12);
      doc.text("Final Settlement", 14, yPos);
      yPos += 7;

      const TDS_RATE = 0.015; // 1.5% on totalEarning
      const tdsAmount = Math.round(totalEarning * TDS_RATE);
      const totalBeforeTDS = totalEarning + upayeTipIncome;
      const netIncomeAfterTDS = totalBeforeTDS - tdsAmount;
      const remainingReceivable = Math.max(0, netIncomeAfterTDS - totalAdvanceReceived);
      const totalEarnings = netIncomeAfterTDS + soloTipIncome;

      doc.setFont("helvetica", "normal");
      doc.setFontSize(10);
      doc.text("Total Earning (from attendance): Rs " + String(totalEarning), 14, yPos);
      yPos += 6;

      if (upayeTipIncome > 0) {
        doc.text("Extra Tip (Upaye): Rs " + String(upayeTipIncome), 14, yPos);
        yPos += 6;
      }

      doc.text("Gross Total: Rs " + String(totalBeforeTDS), 14, yPos);
      yPos += 6;

      doc.setTextColor(220, 38, 38);
      doc.text("Less: TDS @ 1.5%: - Rs " + String(tdsAmount), 14, yPos);
      doc.setTextColor(0, 0, 0);
      yPos += 7;

      doc.setFont("helvetica", "bold");
      doc.setFontSize(11);
      if (soloTipIncome === 0 && totalAdvanceReceived === 0) {
        doc.setTextColor(22, 163, 74);
        doc.setFontSize(13);
      }
      doc.text("Net Income (After TDS): Rs " + String(netIncomeAfterTDS), 14, yPos);
      doc.setTextColor(0, 0, 0);
      yPos += 7;

      if (totalAdvanceReceived > 0) {
        doc.setFont("helvetica", "normal");
        doc.setFontSize(10);
        doc.setTextColor(220, 38, 38);
        doc.text("Less: Amount Received Earlier: - Rs " + String(totalAdvanceReceived), 14, yPos);
        yPos += 6;

        doc.setFont("helvetica", "bold");
        doc.setFontSize(11);
        doc.setTextColor(37, 99, 235);
        doc.text("Remaining to Receive from Company: Rs " + String(remainingReceivable), 14, yPos);
        doc.setTextColor(0, 0, 0);
        yPos += 7;
      }

      if (soloTipIncome > 0) {
        doc.setFont("helvetica", "normal");
        doc.setFontSize(10);
        doc.text("Extra Tip (Solo): Rs " + String(soloTipIncome), 14, yPos);
        yPos += 6;
      }

      if (soloTipIncome > 0 || totalAdvanceReceived > 0) {
        doc.setFont("helvetica", "bold");
        doc.setFontSize(13);
        doc.setTextColor(22, 163, 74);
        doc.text("Total Earnings: Rs " + String(totalEarnings), 14, yPos);
        doc.setTextColor(0, 0, 0);
        yPos += 8;
      }

      // Monthly Running Summary Table (matching Mobile App PDF, with Red Highlight for Replace Avg KM)
      const pdfKmLogs = fullMonthLogs
        .filter((log) => !log.isUnselected && log.km_total != null && log.km_total > 0)
        .sort((a, b) => a.log_date.localeCompare(b.log_date));
      const totalMonthKm = pdfKmLogs.reduce((sum, item) => sum + (item.km_total ?? 0), 0);

      yPos += 6;
      if (yPos > 235) {
        doc.addPage();
        yPos = 20;
      }

      doc.setFont("helvetica", "bold");
      doc.setFontSize(12);
      doc.setTextColor(0, 0, 0);
      doc.text("Monthly Running Summary", 14, yPos);
      yPos += 5;

      const kmTableBody: any[] =
        pdfKmLogs.length === 0
          ? [['No odometer records for this month', '-', '-', '-']]
          : [
              ...pdfKmLogs.map((item) => {
                const adDate = new Date(item.log_date);
                const nd = new NepaliDate(adDate);
                const bsDateStr = `${nd.getDate()} ${NEPALI_MONTHS_ENGLISH[nd.getMonth()]} ${nd.getYear()} (${item.log_date})`;
                const isAutoReplace = isAutoCalculatedReplaceKm(item);
                return [
                  bsDateStr,
                  isAutoReplace ? 'Replace' : String(item.km_start ?? 0),
                  isAutoReplace ? 'Avg' : String(item.km_end ?? 0),
                  `${item.km_total ?? 0} km`,
                ];
              }),
              ['Month Total', '', '', `${totalMonthKm} km`],
            ];

      autoTable(doc, {
        startY: yPos,
        head: [['Date', 'Start', 'End', 'Total']],
        body: kmTableBody,
        theme: 'grid',
        styles: { fontSize: 9, cellPadding: 2.5 },
        headStyles: { fillColor: [37, 99, 235], textColor: 255, fontStyle: 'bold' },
        columnStyles: {
          0: { halign: 'left' },
          1: { halign: 'center' },
          2: { halign: 'center' },
          3: { halign: 'right', fontStyle: 'bold' },
        },
        didParseCell: (data) => {
          if (data.section === 'body' && pdfKmLogs.length > 0) {
            if (data.row.index === pdfKmLogs.length) {
              data.cell.styles.fillColor = [239, 246, 255];
              data.cell.styles.fontStyle = 'bold';
            } else if (isAutoCalculatedReplaceKm(pdfKmLogs[data.row.index])) {
              data.cell.styles.fillColor = [254, 226, 226];
              data.cell.styles.textColor = [153, 27, 27];
              data.cell.styles.fontStyle = 'bold';
            }
          }
        },
      });

      yPos = ((doc as any).lastAutoTable?.finalY || yPos) + 10;

      // Tips Record Table (matching Mobile App PDF, with Upaye vs Solo)
      if (tipsData.length > 0) {
        if (yPos > 235) {
          doc.addPage();
          yPos = 20;
        }
        doc.setFont("helvetica", "bold");
        doc.setFontSize(12);
        doc.setTextColor(0, 0, 0);
        doc.text("Tips Record", 14, yPos);
        yPos += 5;

        const totalTips = tipsData.reduce(
          (sum, t) => sum + (t.extra_tip_amount ?? t.extra_trip_income ?? 0),
          0
        );

        const tipTableBody: any[] = [
          ...tipsData.map((item) => {
            const adDate = new Date(item.log_date);
            const nd = new NepaliDate(adDate);
            const bsDateStr = `${nd.getDate()} ${NEPALI_MONTHS_ENGLISH[nd.getMonth()]} ${nd.getYear()} (${item.log_date})`;
            const parsed = parseUpayeNote(item.extra_tip_note);
            const amt = item.extra_tip_amount ?? item.extra_trip_income ?? 0;
            return [
              bsDateStr,
              parsed.cleanNote || '-',
              parsed.isUpaye ? 'Upaye' : 'Solo',
              `Rs ${amt}`,
            ];
          }),
          ['Total Month Tips', '', '', `Rs ${totalTips}`],
        ];

        autoTable(doc, {
          startY: yPos,
          head: [['Date', 'Location / Note', 'Type', 'Amount']],
          body: tipTableBody,
          theme: 'grid',
          styles: { fontSize: 9, cellPadding: 2.5 },
          headStyles: { fillColor: [37, 99, 235], textColor: 255, fontStyle: 'bold' },
          columnStyles: {
            0: { halign: 'left' },
            1: { halign: 'left' },
            2: { halign: 'center', fontStyle: 'bold' },
            3: { halign: 'right', fontStyle: 'bold' },
          },
          didParseCell: (data) => {
            if (data.section === 'body') {
              if (data.row.index === tipsData.length) {
                data.cell.styles.fillColor = [239, 246, 255];
                data.cell.styles.fontStyle = 'bold';
              } else if (data.column.index === 2) {
                const parsed = parseUpayeNote(tipsData[data.row.index].extra_tip_note);
                data.cell.styles.textColor = parsed.isUpaye ? [37, 99, 235] : [217, 119, 6];
              }
            }
          },
        });
      }
      
      // Footer
      doc.setFontSize(8);
      doc.setFont("helvetica", "normal");
      doc.setTextColor(128);
      const footerY = doc.internal.pageSize.getHeight() - 10;
      doc.text("Generated: " + new Date().toISOString().slice(0, 10), 14, footerY);
      doc.text("Vehicle Attendance System", pageWidth / 2, footerY, { align: "center" });
      
      // Generate filename
      const filename = "Attendance_" + nepaliMonthNameEnglish + "_" + String(currentNepaliYear) + ".pdf";
      doc.save(filename);
    } catch (error) {
      console.error("PDF generation error:", error);
      alert("Error generating PDF: " + (error as Error).message);
    }
  };

  const handlePrevMonth = () => {
    let newMonth = currentNepaliMonth - 1;
    let newYear = currentNepaliYear;
    
    if (newMonth < 0) {
      newMonth = 11; // Chaitra (last month)
      newYear = newYear - 1;
    }
    
    setCurrentNepaliMonth(newMonth);
    setCurrentNepaliYear(newYear);
  };

  const handleNextMonth = () => {
    let newMonth = currentNepaliMonth + 1;
    let newYear = currentNepaliYear;
    
    if (newMonth > 11) {
      newMonth = 0; // Baisakh (first month)
      newYear = newYear + 1;
    }
    
    setCurrentNepaliMonth(newMonth);
    setCurrentNepaliYear(newYear);
  };

  const handleToday = () => {
    const today = new NepaliDate();
    setCurrentNepaliYear(today.getYear());
    setCurrentNepaliMonth(today.getMonth());
  };

  // Get corresponding English month/year for display
  const firstDayBS = new NepaliDate(currentNepaliYear, currentNepaliMonth, 1);
  const firstDayAD = firstDayBS.toJsDate();
  const englishMonthName = firstDayAD.toLocaleString("default", { month: "long" });
  const englishYear = firstDayAD.getFullYear();

  return (
    <div className="min-h-screen bg-gray-50">
      <main className="w-full max-w-6xl mx-auto px-3 sm:px-6 py-4 sm:py-6 pb-20">
        <header className="mb-6">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between mb-4">
            <h1 className="text-xl sm:text-2xl font-bold text-gray-900">
              Vehicle Attendance & Earnings
            </h1>
            <LogoutButton />
          </div>
          
          {/* Month Display and Navigation */}
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between bg-gradient-to-r from-blue-600 to-blue-700 text-white rounded-lg px-4 py-3 sm:px-6 sm:py-4 shadow-lg">
            <button
              type="button"
              onClick={handlePrevMonth}
              className="w-full sm:w-auto px-3 sm:px-4 py-1.5 sm:py-2 text-xs sm:text-sm font-semibold bg-white/20 hover:bg-white/30 rounded-lg transition-colors text-center"
            >
              ← Previous
            </button>
            
            <div className="text-center">
              <div className="text-2xl sm:text-3xl font-bold mb-1 font-mukta">
                {NEPALI_MONTHS[currentNepaliMonth]} {toNepaliNumber(currentNepaliYear)}
              </div>
              <div className="text-sm opacity-90">
                {englishMonthName} {englishYear}
              </div>
            </div>
            
            <button
              type="button"
              onClick={handleNextMonth}
              className="w-full sm:w-auto px-3 sm:px-4 py-1.5 sm:py-2 text-xs sm:text-sm font-semibold bg-white/20 hover:bg-white/30 rounded-lg transition-colors text-center"
            >
              Next →
            </button>
          </div>
          
          <div className="mt-3 text-center">
            <button
              type="button"
              onClick={handleToday}
              className="px-4 py-1.5 text-sm font-medium text-blue-700 bg-blue-50 border border-blue-300 rounded-lg hover:bg-blue-100"
            >
              Go to Today
            </button>
          </div>
        </header>

        {/* Last Fuel Bill Date Card */}
        <section className="mb-4 bg-gradient-to-r from-orange-50 to-orange-100 border-2 border-orange-300 rounded-xl p-4 shadow-md">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div className="flex-1">
              <div className="flex items-center gap-2 mb-2">
                <span className="text-2xl">📅</span>
                <h3 className="text-base font-bold text-gray-800">Last Fuel Bill End Date</h3>
              </div>
              <p className="text-xs text-gray-600 mb-3">
                The last date your previous fuel bill ended. Next bill starts from the day after this date.
              </p>
              
              <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3">
                <input
                  type="date"
                  value={tempLastBillDate || lastBillDateFromDB || "2026-01-15"}
                  onChange={(e) => setTempLastBillDate(e.target.value)}
                  readOnly={!isEditingLastBillDate}
                  className={`flex-1 max-w-xs rounded-lg border px-3 py-2 text-sm font-medium ${
                    isEditingLastBillDate
                      ? 'border-orange-400 bg-white text-gray-900 focus:outline-none focus:ring-2 focus:ring-orange-500'
                      : 'border-gray-300 bg-gray-100 text-gray-700 cursor-not-allowed'
                  }`}
                />
                
                {!isEditingLastBillDate ? (
                  <button
                    type="button"
                    onClick={() => {
                      setTempLastBillDate(lastBillDateFromDB || "2026-01-15");
                      setIsEditingLastBillDate(true);
                    }}
                    className="w-full sm:w-auto px-4 py-2 text-sm font-semibold text-orange-700 bg-white border-2 border-orange-300 rounded-lg hover:bg-orange-50 transition-colors shadow-sm"
                  >
                    ✏️ Edit Date
                  </button>
                ) : (
                  <div className="flex gap-2 w-full sm:w-auto">
                    <button
                      type="button"
                      onClick={handleUpdateLastBillDate}
                      disabled={updateLastBillDateMutation.isPending}
                      className="flex-1 sm:flex-none px-4 py-2 text-sm font-semibold text-white bg-green-600 rounded-lg hover:bg-green-700 transition-colors shadow-sm disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      {updateLastBillDateMutation.isPending ? '⏳ Saving...' : '💾 Save'}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setTempLastBillDate(lastBillDateFromDB || "2026-01-15");
                        setIsEditingLastBillDate(false);
                      }}
                      className="flex-1 sm:flex-none px-4 py-2 text-sm font-semibold text-gray-700 bg-white border-2 border-gray-300 rounded-lg hover:bg-gray-50 transition-colors shadow-sm"
                    >
                      ✖️ Cancel
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        </section>

        <section className="mb-4 rounded-lg bg-white p-3 shadow-sm">
          <h2 className="text-sm font-semibold text-gray-800 mb-2">
            Monthly Summary
          </h2>
          {isLoading ? (
            <p className="text-xs text-gray-500">Loading attendance...</p>
          ) : (
            <div className="grid grid-cols-2 gap-2 text-xs">
              <div className="flex flex-col">
                <span className="text-gray-500">Present Days</span>
                <span className="font-semibold">{summary.totalPresentDays}</span>
              </div>
              <div className="flex flex-col">
                <span className="text-gray-500">Extra Tips (Rs.)</span>
                <span className="font-semibold">
                  {summary.totalExtraTips.toLocaleString("en-IN")}
                </span>
              </div>
              <div className="flex flex-col">
                <span className="text-gray-500">Replacement Days</span>
                <span className="font-semibold text-red-600">
                  {summary.totalReplacementDays}
                </span>
              </div>
              <div className="flex flex-col">
                <span className="text-gray-500">Total KM Run</span>
                <span className="font-semibold text-purple-600">
                  {summary.totalKm.toLocaleString("en-IN")} km
                </span>
              </div>
              <div className="flex flex-col">
                <span className="text-gray-500">Extra Trips (Rs.)</span>
                <span className="font-semibold">
                  {summary.totalExtraIncome.toLocaleString("en-IN")}
                </span>
              </div>
              <div className="flex flex-col">
                <span className="text-gray-500">Deductions (Rs.)</span>
                <span className="font-semibold text-red-600">
                  -{summary.totalDeductions.toLocaleString("en-IN")}
                </span>
              </div>
              <div className="col-span-2 h-px bg-gray-100 my-1" />
              <div className="col-span-2 flex justify-between items-center">
                <span className="text-gray-700 font-semibold">Net Income (Rs.)</span>
                <span className="text-lg font-bold text-green-700">
                  {summary.netIncome.toLocaleString("en-IN")}
                </span>
              </div>
            </div>
          )}
        </section>

        <section className="rounded-lg bg-white p-2 shadow-sm overflow-x-auto">
          <div className="min-w-[560px] sm:min-w-0">
            <div className="grid grid-cols-7 text-center text-[10px] font-semibold text-gray-600 mb-1">
              <span>Sun</span>
              <span>Mon</span>
              <span>Tue</span>
              <span>Wed</span>
              <span>Thu</span>
              <span>Fri</span>
              <span>Sat</span>
            </div>

            <div className="grid grid-cols-7 gap-1">
            {calendarCells.map((cell, index) => {
              if (!cell) {
                return (
                  <div
                    key={index}
                    className="min-h-[90px] rounded-md border border-gray-100 bg-gray-50"
                  />
                );
              }

              // Get current date in Nepal timezone (UTC+5:45)
              const nepalTimeStr = new Date().toLocaleString('en-US', { 
                timeZone: 'Asia/Kathmandu',
                year: 'numeric',
                month: '2-digit',
                day: '2-digit'
              });
              const [month, day, year] = nepalTimeStr.split('/');
              const todayNepalStr = `${year}-${month.padStart(2, '0')}-${day.padStart(2, '0')}`;
              
              // Check if this cell's date is today
              const isToday = cell.log_date === todayNepalStr;

              // Check if this day has missing data (before today)
              const isPastDate = cell.log_date < todayNepalStr;
              const hasMissingData = isPastDate && (
                cell.isUnselected || 
                (cell.status === 'present' && !cell.km_total)
              );

              // Get English date for display
              const cellDate = new Date(cell.log_date);
              const englishDay = cellDate.getDate();
              
              // Get Nepali date for this specific day
              const nepaliDateObj = new NepaliDate(cellDate);
              const nepaliDay = nepaliDateObj.getDate();

              return (
                <DayCard
                  key={cell.log_date}
                  dateLabel={String(englishDay)}
                  nepaliDateLabel={toNepaliNumber(nepaliDay)}
                  log={cell}
                  isSaving={mutation.isPending || deleteMutation.isPending}
                  isToday={isToday}
                  hasMissingData={hasMissingData}
                  onChangeStatus={(status) =>
                    handleStatusChange(cell.log_date, status)
                  }
                  onChangeExtra={(extra) =>
                    handleExtraChange(cell.log_date, extra)
                  }
                  onOpenTip={() => handleOpenTip(cell)}
                  onOpenKm={() => handleOpenKm(cell)}
                  onOpenReplaceCost={() => handleOpenReplaceCost(cell)}
                />
              );
            })}
            </div>
          </div>
        </section>

        {tipModal && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
            <div className="w-full max-w-sm mx-4 rounded-lg bg-white p-4 shadow-lg">
              <h3 className="mb-2 text-base font-semibold text-gray-900">
                Extra Tip Details
              </h3>
              <p className="mb-3 text-xs text-gray-600">
                Note where this tip came from and how much you expect.
              </p>
              <div className="mb-2 flex flex-col gap-1">
                <label className="text-xs text-gray-700">Where was your tip?</label>
                <input
                  type="text"
                  value={tipModal.note}
                  onChange={(e) =>
                    setTipModal((prev) =>
                      prev
                        ? { ...prev, note: e.target.value }
                        : prev
                    )
                  }
                  className="w-full rounded border border-gray-300 px-2 py-1 text-sm focus:outline-none focus:ring-1 focus:ring-blue-500"
                  placeholder="e.g. Evening market return, special trip"
                />
              </div>
              <div className="mb-3 flex flex-col gap-1">
                <label className="text-xs text-gray-700">
                  Expected tip amount (Rs.)
                </label>
                <input
                  type="number"
                  min={0}
                  value={tipModal.amount}
                  onChange={(e) =>
                    setTipModal((prev) =>
                      prev
                        ? { ...prev, amount: e.target.value }
                        : prev
                    )
                  }
                  className="w-full rounded border border-gray-300 px-2 py-1 text-sm focus:outline-none focus:ring-1 focus:ring-blue-500"
                  placeholder="e.g. 500"
                />
              </div>
              <label className="mb-4 flex items-center justify-between rounded-lg border border-blue-200 bg-blue-50/70 px-3 py-2 cursor-pointer">
                <div>
                  <div className="text-xs font-semibold text-gray-800">Upaye ho? / उपाय हो ?</div>
                  <div className="text-[11px] text-gray-500">
                    {tipModal.isUpaye ? "Included in Company / Upaye Total (before TDS)" : "Personal / Solo Tip (added after TDS)"}
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={tipModal.isUpaye}
                  onChange={(e) =>
                    setTipModal((prev) =>
                      prev ? { ...prev, isUpaye: e.target.checked } : prev
                    )
                  }
                  className="h-4 w-4 accent-blue-600 rounded"
                />
              </label>
              <div className="flex justify-end gap-2 text-sm">
                <button
                  type="button"
                  onClick={handleTipCancel}
                  className="rounded border border-gray-300 px-3 py-1 text-gray-700 hover:bg-gray-50"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleTipSubmit}
                  className="rounded bg-blue-600 px-3 py-1 font-semibold text-white hover:bg-blue-700"
                >
                  Save tip
                </button>
              </div>
            </div>
          </div>
        )}

        {kmModal && (() => {
          const kmCurrentIndex = fullMonthLogs.findIndex((l) => l.log_date === kmModal.log_date);
          const canGoPrev = kmCurrentIndex > 0;
          const canGoNext =
            kmCurrentIndex >= 0 &&
            kmCurrentIndex < fullMonthLogs.length - 1 &&
            !isFutureDateStr(fullMonthLogs[kmCurrentIndex + 1].log_date);
          const kmAdDate = new Date(kmModal.log_date);
          const kmNepaliDate = new NepaliDate(kmAdDate);
          const kmNepaliDateStr = `${NEPALI_MONTHS[kmNepaliDate.getMonth()]} ${toNepaliNumber(kmNepaliDate.getDate())}, ${toNepaliNumber(kmNepaliDate.getYear())}`;

          return (
            <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-2">
              <div className="flex items-center justify-center gap-3 w-full max-w-lg">
                {/* Left (Previous Date) Floating Button */}
                <button
                  type="button"
                  onClick={() => handleKmNavigate(-1)}
                  disabled={!canGoPrev}
                  aria-label="Previous day"
                  title="Previous day"
                  className={`hidden sm:flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white/95 shadow-lg border border-gray-200 transition ${
                    canGoPrev
                      ? "text-gray-800 hover:bg-purple-600 hover:text-white hover:border-purple-600 cursor-pointer"
                      : "text-gray-300 opacity-50 cursor-not-allowed"
                  }`}
                >
                  <svg className="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M15 19l-7-7 7-7" />
                  </svg>
                </button>

                <div className="w-full max-w-sm rounded-lg bg-white p-4 shadow-lg">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <h3 className="text-base font-semibold text-gray-900">
                      Kilometer Details
                    </h3>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => handleKmNavigate(-1)}
                        disabled={!canGoPrev}
                        aria-label="Previous day"
                        className={`sm:hidden rounded border px-2 py-0.5 text-xs font-bold ${
                          canGoPrev
                            ? "border-gray-300 text-gray-700 hover:bg-gray-100"
                            : "border-gray-200 text-gray-300 cursor-not-allowed"
                        }`}
                      >
                        &lt;
                      </button>
                      <span className="rounded-full bg-purple-50 border border-purple-200 px-2.5 py-0.5 text-xs font-semibold text-purple-700 font-mukta">
                        {kmNepaliDateStr} ({kmModal.log_date})
                      </span>
                      <button
                        type="button"
                        onClick={() => handleKmNavigate(1)}
                        disabled={!canGoNext}
                        aria-label="Next day"
                        className={`sm:hidden rounded border px-2 py-0.5 text-xs font-bold ${
                          canGoNext
                            ? "border-gray-300 text-gray-700 hover:bg-gray-100"
                            : "border-gray-200 text-gray-300 cursor-not-allowed"
                        }`}
                      >
                        &gt;
                      </button>
                    </div>
                  </div>
                  <p className="mb-3 text-xs text-gray-600">
                    Enter the starting and ending kilometer readings for the day.
                  </p>
                  <div className="mb-2 flex flex-col gap-1">
                    <label className="text-xs text-gray-700">Starting KM</label>
                    <input
                      type="number"
                      min={0}
                      value={kmModal.km_start}
                      onChange={(e) =>
                        setKmModal((prev) =>
                          prev
                            ? { ...prev, km_start: e.target.value }
                            : prev
                        )
                      }
                      className="w-full rounded border border-gray-300 px-2 py-1 text-sm focus:outline-none focus:ring-1 focus:ring-purple-500"
                      placeholder="e.g. 12300"
                    />
                  </div>
                  <div className="mb-3 flex flex-col gap-1">
                    <label className="text-xs text-gray-700">
                      Ending KM
                    </label>
                    <input
                      type="number"
                      min={0}
                      value={kmModal.km_end}
                      onChange={(e) =>
                        setKmModal((prev) =>
                          prev
                            ? { ...prev, km_end: e.target.value }
                            : prev
                        )
                      }
                      className="w-full rounded border border-gray-300 px-2 py-1 text-sm focus:outline-none focus:ring-1 focus:ring-purple-500"
                      placeholder="e.g. 12350"
                    />
                  </div>
                  {kmModal.km_start && kmModal.km_end && Number(kmModal.km_end) > Number(kmModal.km_start) && (
                    <div className="mb-3 rounded bg-purple-50 p-2 text-center">
                      <span className="text-xs text-gray-600">Total KM: </span>
                      <span className="text-sm font-bold text-purple-600">
                        {Number(kmModal.km_end) - Number(kmModal.km_start)} km
                      </span>
                    </div>
                  )}
                  <div className="flex items-center justify-between gap-2 text-sm">
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => handleKmNavigate(-1)}
                        disabled={!canGoPrev}
                        className={`rounded border px-2.5 py-1 text-xs font-medium ${
                          canGoPrev
                            ? "border-gray-300 text-gray-700 hover:bg-gray-50"
                            : "border-gray-200 text-gray-300 cursor-not-allowed"
                        }`}
                      >
                        &larr; Prev
                      </button>
                      <button
                        type="button"
                        onClick={() => handleKmNavigate(1)}
                        disabled={!canGoNext}
                        className={`rounded border px-2.5 py-1 text-xs font-medium ${
                          canGoNext
                            ? "border-gray-300 text-gray-700 hover:bg-gray-50"
                            : "border-gray-200 text-gray-300 cursor-not-allowed"
                        }`}
                      >
                        Next &rarr;
                      </button>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={handleKmCancel}
                        className="rounded border border-gray-300 px-3 py-1 text-gray-700 hover:bg-gray-50"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        onClick={handleKmSubmit}
                        className="rounded bg-purple-600 px-3 py-1 font-semibold text-white hover:bg-purple-700"
                      >
                        Save KM
                      </button>
                    </div>
                  </div>
                </div>

                {/* Right (Next Date) Floating Button */}
                <button
                  type="button"
                  onClick={() => handleKmNavigate(1)}
                  disabled={!canGoNext}
                  aria-label="Next day"
                  title="Next day"
                  className={`hidden sm:flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white/95 shadow-lg border border-gray-200 transition ${
                    canGoNext
                      ? "text-gray-800 hover:bg-purple-600 hover:text-white hover:border-purple-600 cursor-pointer"
                      : "text-gray-300 opacity-50 cursor-not-allowed"
                  }`}
                >
                  <svg className="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M9 5l7 7-7 7" />
                  </svg>
                </button>
              </div>
            </div>
          );
        })()}

        {replaceCostModal && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
            <div className="w-full max-w-sm rounded-lg bg-white p-4 shadow-lg">
              <h3 className="mb-1 text-base font-semibold text-gray-900">
                Edit Replacement Price
              </h3>
              <p className="mb-3 text-xs text-gray-600">
                Update the replacement vehicle charge for <span className="font-semibold">{replaceCostModal.log_date}</span> only. Other dates remain unaffected.
              </p>
              <div className="mb-4 flex flex-col gap-1">
                <label className="text-xs text-gray-700">Replacement Price (Rs.)</label>
                <input
                  type="number"
                  min={0}
                  value={replaceCostModal.cost}
                  onChange={(e) =>
                    setReplaceCostModal((prev) =>
                      prev ? { ...prev, cost: e.target.value } : prev
                    )
                  }
                  className="w-full rounded border border-gray-300 px-2.5 py-1.5 text-sm focus:outline-none focus:ring-1 focus:ring-orange-500"
                  placeholder="e.g. 3000"
                />
              </div>
              <div className="flex justify-end gap-2 text-sm">
                <button
                  type="button"
                  onClick={() => setReplaceCostModal(null)}
                  className="rounded border border-gray-300 px-3 py-1 text-gray-700 hover:bg-gray-50"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleSaveReplaceCost}
                  className="rounded bg-orange-600 px-3 py-1 font-semibold text-white hover:bg-orange-700"
                >
                  Save Price
                </button>
              </div>
            </div>
          </div>
        )}

        {fuelBillModal && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
            <div className="w-full max-w-md mx-4 rounded-lg bg-white p-4 sm:p-6 shadow-lg">
              <h3 className="mb-3 text-lg font-bold text-gray-900">
                ⛽ Generate Fuel Bill
              </h3>
              {/* Last Bill End Date - Editable */}
              <div className="mb-3 flex flex-col gap-1">
                <div className="flex items-center justify-between mb-1">
                  <label className="text-sm font-medium text-gray-700">Last Bill Ended On</label>
                  {!isEditingLastBillDate ? (
                    <button
                      type="button"
                      onClick={() => setIsEditingLastBillDate(true)}
                      className="text-xs font-medium text-blue-600 hover:text-blue-700 px-2 py-1 rounded border border-blue-300 hover:bg-blue-50"
                    >
                      ✏️ Edit
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={handleUpdateLastBillDate}
                      disabled={updateFuelBillMutation.isPending}
                      className="text-xs font-medium text-green-600 hover:text-green-700 px-2 py-1 rounded border border-green-300 hover:bg-green-50 disabled:opacity-50"
                    >
                      {updateFuelBillMutation.isPending ? 'Saving...' : '💾 Save'}
                    </button>
                  )}
                </div>
                <input
                  type="date"
                  value={tempLastBillDate}
                  onChange={(e) => setTempLastBillDate(e.target.value)}
                  readOnly={!isEditingLastBillDate}
                  className={`w-full rounded border px-3 py-2 text-sm ${
                    isEditingLastBillDate
                      ? 'border-blue-400 bg-white text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500'
                      : 'border-gray-300 bg-gray-100 text-gray-600 cursor-not-allowed'
                  }`}
                />
                <p className="text-xs text-gray-500 mt-1">
                  {isEditingLastBillDate ? 'Edit if the previous bill end date was wrong' : 'Previous bill ended on this date'}
                </p>
              </div>

              {/* Bill Start Date - Auto-calculated from last bill */}
              <div className="mb-3 flex flex-col gap-1">
                <label className="text-sm font-medium text-gray-700">Bill Start Date (From)</label>
                <input
                  type="date"
                  value={fuelBillModal.start_date}
                  readOnly
                  className="w-full rounded border border-gray-300 bg-gray-100 px-3 py-2 text-sm text-gray-600 cursor-not-allowed"
                />
                <p className="text-xs text-gray-500 mt-1">
                  Auto-calculated as day after last bill (edit last bill date to change this)
                </p>
              </div>

              <div className="mb-3 flex flex-col gap-1">
                <label className="text-sm font-medium text-gray-700">Bill End Date (To)</label>
                <input
                  type="date"
                  value={fuelBillModal.end_date}
                  onChange={(e) =>
                    setFuelBillModal((prev) =>
                      prev
                        ? { ...prev, end_date: e.target.value }
                        : prev
                    )
                  }
                  className="w-full rounded border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-orange-500"
                />
              </div>

              {/* Calculation Display */}
              <div className="mb-4 rounded-lg bg-orange-50 p-4 border border-orange-200">
                <div className="grid grid-cols-2 gap-3 text-sm">
                  <div>
                    <span className="text-gray-600">Period:</span>
                    <p className="font-semibold text-gray-800 mt-1">
                      {new Date(fuelBillModal.start_date).toLocaleDateString()} - {new Date(fuelBillModal.end_date).toLocaleDateString()}
                    </p>
                  </div>
                  <div>
                    <span className="text-gray-600">Total KM:</span>
                    <p className="font-bold text-purple-600 text-lg mt-1">
                      {fuelBillCalculatedKm.totalKm.toLocaleString()} km
                    </p>
                  </div>
                  <div className="col-span-2">
                    <span className="text-gray-600">Expected Fuel (÷ 7.5):</span>
                    <p className="font-bold text-orange-600 text-2xl mt-1">
                      {fuelBillCalculatedKm.expectedLiters.toLocaleString()} Liters
                    </p>
                  </div>
                </div>
              </div>

              <div className="mb-4 flex flex-col gap-1">
                <label className="text-sm font-medium text-gray-700">
                  Actual Fuel Given (Optional)
                </label>
                <input
                  type="number"
                  min={0}
                  step="0.01"
                  value={fuelBillModal.actual_liters}
                  onChange={(e) =>
                    setFuelBillModal((prev) =>
                      prev
                        ? { ...prev, actual_liters: e.target.value }
                        : prev
                    )
                  }
                  className="w-full rounded border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-orange-500"
                  placeholder="e.g. 45.5"
                />
                <p className="text-xs text-gray-500 mt-1">
                  Enter the actual liters provided by the company
                </p>
                {fuelBillModal.actual_liters.trim() !== "" && !Number.isNaN(Number(fuelBillModal.actual_liters)) && (() => {
                  const actual = Number(fuelBillModal.actual_liters);
                  const expected = fuelBillCalculatedKm.expectedLiters;
                  const diff = Number((actual - expected).toFixed(2));
                  const absDiff = Math.abs(diff);
                  const isLess = diff < -0.005;
                  const isMore = diff > 0.005;
                  return (
                    <div
                      className={`mt-2 rounded-lg border px-3 py-2 text-xs font-semibold flex items-center justify-between ${
                        isLess
                          ? "bg-red-50 border-red-200 text-red-700"
                          : "bg-green-50 border-green-200 text-green-700"
                      }`}
                    >
                      <span>
                        {isLess
                          ? "Less Fuel Received / कम इन्धन:"
                          : isMore
                          ? "More Fuel Received / बढी इन्धन:"
                          : "Exact Fuel Match / ठिक इन्धन:"}
                      </span>
                      <span className="text-sm font-bold">
                        {isLess
                          ? `-${absDiff} L (${absDiff} L Less)`
                          : isMore
                          ? `+${absDiff} L (${absDiff} L More)`
                          : "0 L (Exact)"}
                      </span>
                    </div>
                  );
                })()}
              </div>

              <div className="flex justify-end gap-3">
                <button
                  type="button"
                  onClick={handleFuelBillCancel}
                  className="rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleFuelBillSubmit}
                  className="rounded-lg bg-orange-600 px-4 py-2 text-sm font-semibold text-white hover:bg-orange-700"
                >
                  💾 Save Fuel Bill
                </button>
              </div>
            </div>
          </div>
        )}

        {/* KM List Modal */}
        {showKmListModal && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
            <div className="w-full max-w-2xl max-h-[80vh] mx-4 rounded-lg bg-white shadow-lg overflow-hidden flex flex-col">
              <div className="p-4 sm:p-6 border-b border-gray-200">
                <div className="flex items-center justify-between">
                  <h3 className="text-xl font-bold text-gray-900">
                    📊 Kilometer Record / किलोमिटर रेकर्ड
                  </h3>
                  <button
                    onClick={() => setShowKmListModal(false)}
                    className="text-gray-400 hover:text-gray-600 text-2xl font-bold"
                  >
                    ×
                  </button>
                </div>
                <p className="text-sm text-gray-600 mt-2">
                  Total records: {kmList.length}
                </p>
              </div>
              
              <div className="flex-1 overflow-y-auto p-4 sm:p-6">
                <div className="space-y-3">
                  {kmList.map((km) => {
                    const adDate = new Date(km.date);
                    const nepaliDate = new NepaliDate(adDate);
                    const nepaliDateStr = `${NEPALI_MONTHS[nepaliDate.getMonth()]} ${toNepaliNumber(nepaliDate.getDate())}, ${toNepaliNumber(nepaliDate.getYear())}`;
                    
                    return (
                      <div
                        key={km.date}
                        className={`flex justify-between items-center p-4 rounded-lg border hover:shadow-md transition-shadow ${
                          km.isAutoReplaceAvg
                            ? "bg-red-50 border-red-300"
                            : "bg-gradient-to-r from-purple-50 to-white border-purple-200"
                        }`}
                      >
                        <div className="flex-1">
                          <div className="flex items-center gap-2 mb-2 flex-wrap">
                            <span className="text-base font-bold text-gray-800 font-mukta">
                              {nepaliDateStr}
                            </span>
                            <span className="text-xs text-gray-500 bg-gray-100 px-2 py-1 rounded">
                              {km.date}
                            </span>
                            {km.isAutoReplaceAvg && (
                              <span className="text-xs font-bold text-red-700 bg-red-100 border border-red-300 px-2 py-0.5 rounded-full">
                                Replace (Avg)
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-3 text-sm text-gray-600">
                            {km.isAutoReplaceAvg ? (
                              <span className="text-xs font-medium text-red-700">
                                Auto-calculated from alternating days in this month
                              </span>
                            ) : (
                              <>
                                <span className="flex items-center gap-1">
                                  <span className="font-medium">Start:</span>
                                  <span className="font-semibold text-purple-600">{km.km_start.toLocaleString()} km</span>
                                </span>
                                <span className="text-gray-400">→</span>
                                <span className="flex items-center gap-1">
                                  <span className="font-medium">End:</span>
                                  <span className="font-semibold text-purple-600">{km.km_end.toLocaleString()} km</span>
                                </span>
                              </>
                            )}
                          </div>
                        </div>
                        <div className={`text-right ml-4 px-4 py-2 rounded-lg ${
                          km.isAutoReplaceAvg ? "bg-red-100" : "bg-purple-100"
                        }`}>
                          <div className={`text-xs font-medium ${km.isAutoReplaceAvg ? "text-red-700" : "text-purple-600"}`}>Total</div>
                          <div className={`text-lg font-bold ${km.isAutoReplaceAvg ? "text-red-800" : "text-purple-700"}`}>
                            {km.km_total.toLocaleString()} km
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="p-4 border-t border-gray-200 bg-gray-50">
                <button
                  onClick={() => setShowKmListModal(false)}
                  className="w-full px-4 py-2 bg-purple-600 text-white rounded-lg hover:bg-purple-700 font-semibold"
                >
                  Close
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Monthly Running Summary Table (matching Mobile App) */}
        <section className="mt-4 bg-white rounded-xl border border-gray-200 shadow-md overflow-hidden">
          <div className="px-4 py-3.5 sm:px-6 flex items-center justify-between border-b border-gray-200">
            <div className="flex items-center gap-2.5">
              <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-blue-50 text-blue-600 font-bold text-sm">
                🛣️
              </span>
              <h3 className="text-base sm:text-lg font-bold text-gray-900 font-mukta">
                Monthly Running Summary / मासिक गाडी चलेको विवरण
              </h3>
            </div>
            {kmList.length > 0 && (
              <span className="rounded-full bg-blue-50 px-3 py-1 text-xs sm:text-sm font-bold text-blue-600">
                {kmList.reduce((acc, k) => acc + k.km_total, 0).toLocaleString()} km
              </span>
            )}
          </div>

          {kmList.length === 0 ? (
            <div className="py-8 px-4 text-center text-sm text-gray-500 italic">
              No odometer records for this month / यस महिना कुनै किलोमिटर रेकर्ड छैन
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="bg-slate-50 border-b border-gray-200 text-xs font-bold text-gray-500">
                    <th className="py-2.5 px-4 sm:px-6">Date / मिति</th>
                    <th className="py-2.5 px-3 text-center">Start / सुरु</th>
                    <th className="py-2.5 px-3 text-center">End / अन्तिम</th>
                    <th className="py-2.5 px-4 sm:px-6 text-right">Total / जम्मा</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 text-sm">
                  {kmList.map((km) => {
                    const adDate = new Date(km.date);
                    const nepaliDate = new NepaliDate(adDate);
                    const nepaliDateStr = `${toNepaliNumber(nepaliDate.getYear())} ${NEPALI_MONTHS[nepaliDate.getMonth()]} ${toNepaliNumber(nepaliDate.getDate())}`;

                    return (
                      <tr
                        key={km.date}
                        className={km.isAutoReplaceAvg ? "bg-red-100/80" : "hover:bg-gray-50"}
                      >
                        <td className="py-2.5 px-4 sm:px-6">
                          <div className={`font-bold font-mukta ${km.isAutoReplaceAvg ? "text-red-900" : "text-gray-900"}`}>
                            {nepaliDateStr}
                          </div>
                          <div className={`text-xs ${km.isAutoReplaceAvg ? "text-red-700" : "text-gray-500"}`}>
                            {km.date}
                          </div>
                        </td>
                        <td className={`py-2.5 px-3 text-center ${km.isAutoReplaceAvg ? "font-bold text-red-900" : "text-gray-800"}`}>
                          {km.isAutoReplaceAvg ? "Replace / सट्टा" : km.km_start.toLocaleString()}
                        </td>
                        <td className={`py-2.5 px-3 text-center ${km.isAutoReplaceAvg ? "font-bold text-red-900" : "text-gray-800"}`}>
                          {km.isAutoReplaceAvg ? "Avg / औसत" : km.km_end.toLocaleString()}
                        </td>
                        <td className={`py-2.5 px-4 sm:px-6 text-right font-bold ${km.isAutoReplaceAvg ? "text-red-600" : "text-blue-600"}`}>
                          {km.km_total.toLocaleString()} km
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
                <tfoot>
                  <tr className="bg-slate-50 border-t border-gray-200 font-bold text-sm">
                    <td colSpan={3} className="py-3 px-4 sm:px-6 text-gray-800 font-mukta">
                      Month Total / महिनाको जम्मा
                    </td>
                    <td className="py-3 px-4 sm:px-6 text-right text-blue-700">
                      {kmList.reduce((acc, k) => acc + k.km_total, 0).toLocaleString()} km
                    </td>
                  </tr>
                </tfoot>
              </table>
            </div>
          )}
        </section>

        {/* Tips List */}
        {tipsList.length > 0 && (
          <section className="mt-4 bg-white rounded-lg p-4 sm:p-6 shadow-md">
            <h3 className="text-lg font-bold mb-4 text-gray-800">
              Tips Record / टिप रेकर्ड
            </h3>
            <div className="space-y-2">
              {tipsList.map((tip) => {
                const adDate = new Date(tip.date);
                const nepaliDate = new NepaliDate(adDate);
                const nepaliDateStr = `${NEPALI_MONTHS[nepaliDate.getMonth()]} ${toNepaliNumber(nepaliDate.getDate())}, ${toNepaliNumber(nepaliDate.getYear())}`;
                const parsed = parseUpayeNote(tip.note);
                
                return (
                  <div
                    key={tip.date}
                    className="flex justify-between items-center p-3 bg-gray-50 rounded-lg border border-gray-200"
                  >
                    <div className="flex-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-sm font-semibold text-gray-700 font-mukta">
                          {nepaliDateStr}
                        </span>
                        <span className="text-xs text-gray-500">
                          ({tip.date})
                        </span>
                        <span
                          className={`text-[11px] font-bold px-2 py-0.5 rounded-full ${
                            parsed.isUpaye
                              ? "bg-blue-100 text-blue-700"
                              : "bg-amber-100 text-amber-700"
                          }`}
                        >
                          {parsed.isUpaye ? "Upaye" : "Solo"}
                        </span>
                      </div>
                      <p className="text-sm text-gray-600 mt-1">
                        {parsed.cleanNote || "-"}
                      </p>
                    </div>
                    <div className="text-right ml-4">
                      <span className="text-sm font-bold text-green-600">
                        Rs. {tip.amount.toLocaleString()}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {/* Fuel Bill Records */}
        {fuelBills.length > 0 && (
          <section className="mt-4 bg-white rounded-lg p-4 sm:p-6 shadow-md">
            <h3 className="text-lg font-bold mb-4 text-gray-800">
              Fuel Bill Records / ईंधन बिल रेकर्ड
            </h3>
            
            {/* Last Bill Date Card */}
            <div className="mb-6 bg-gradient-to-r from-orange-50 to-orange-100 border-2 border-orange-300 rounded-xl p-4 sm:p-5 shadow-sm">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div className="flex-1">
                  <div className="flex items-center gap-2 mb-2">
                    <span className="text-2xl">📅</span>
                    <h4 className="text-base font-bold text-gray-800">Last Fuel Bill End Date</h4>
                  </div>
                  <p className="text-sm text-gray-600 mb-3">
                    This is the last date your previous fuel bill ended. Edit it if there was a mistake.
                  </p>
                  
                  <div className="flex items-center gap-3">
                    <input
                      type="date"
                      value={tempLastBillDate || fuelBills[0].end_date}
                      onChange={(e) => setTempLastBillDate(e.target.value)}
                      readOnly={!isEditingLastBillDate}
                      className={`flex-1 max-w-xs rounded-lg border px-3 py-2.5 text-sm font-medium ${
                        isEditingLastBillDate
                          ? 'border-orange-400 bg-white text-gray-900 focus:outline-none focus:ring-2 focus:ring-orange-500'
                          : 'border-gray-300 bg-gray-100 text-gray-700 cursor-not-allowed'
                      }`}
                    />
                    
                    {!isEditingLastBillDate ? (
                      <button
                        type="button"
                        onClick={() => {
                          setTempLastBillDate(fuelBills[0].end_date);
                          setIsEditingLastBillDate(true);
                        }}
                        className="px-4 py-2.5 text-sm font-semibold text-orange-700 bg-white border-2 border-orange-300 rounded-lg hover:bg-orange-50 transition-colors shadow-sm"
                      >
                        ✏️ Edit Date
                      </button>
                    ) : (
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={handleUpdateLastBillDate}
                          disabled={updateFuelBillMutation.isPending}
                          className="px-4 py-2.5 text-sm font-semibold text-white bg-green-600 rounded-lg hover:bg-green-700 transition-colors shadow-sm disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          {updateFuelBillMutation.isPending ? '⏳ Saving...' : '💾 Save'}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setTempLastBillDate(fuelBills[0].end_date);
                            setIsEditingLastBillDate(false);
                          }}
                          className="px-4 py-2.5 text-sm font-semibold text-gray-700 bg-white border-2 border-gray-300 rounded-lg hover:bg-gray-50 transition-colors shadow-sm"
                        >
                          ✖️ Cancel
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </div>

            {/* Fuel Bills Table */}
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-gray-100">
                  <tr>
                    <th className="px-3 py-2 text-left font-semibold text-gray-700">Period</th>
                    <th className="px-3 py-2 text-right font-semibold text-gray-700">Total KM</th>
                    <th className="px-3 py-2 text-right font-semibold text-gray-700">Expected Liters</th>
                    <th className="px-3 py-2 text-right font-semibold text-gray-700">Actual Liters</th>
                    <th className="px-3 py-2 text-right font-semibold text-gray-700">Difference (More / Less)</th>
                  </tr>
                </thead>
                <tbody>
                  {fuelBills.map((bill, index) => {
                    const hasActual = bill.actual_liters != null;
                    const diff = hasActual ? Number((bill.actual_liters! - bill.expected_liters).toFixed(2)) : 0;
                    const absDiff = Math.abs(diff);
                    const isLess = hasActual && diff < -0.005;
                    const isMore = hasActual && diff > 0.005;
                    return (
                    <tr key={index} className="border-b border-gray-200 hover:bg-gray-50">
                      <td className="px-3 py-3 text-gray-700">
                        {bill.start_date} → {bill.end_date}
                      </td>
                      <td className="px-3 py-3 text-right font-medium text-purple-600">
                        {bill.total_km.toLocaleString()} km
                      </td>
                      <td className="px-3 py-3 text-right font-medium text-blue-600">
                        {bill.expected_liters.toLocaleString()} L
                      </td>
                      <td className="px-3 py-3 text-right font-medium text-green-600">
                        {bill.actual_liters != null ? `${bill.actual_liters.toLocaleString()} L` : '-'}
                      </td>
                      <td className="px-3 py-3 text-right">
                        {!hasActual ? (
                          <span className="text-gray-400">-</span>
                        ) : (
                          <span
                            className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-bold ${
                              isLess
                                ? "bg-red-100 text-red-700"
                                : "bg-green-100 text-green-700"
                            }`}
                          >
                            {isLess
                              ? `-${absDiff} L Less`
                              : isMore
                              ? `+${absDiff} L More`
                              : "0 L Exact"}
                          </span>
                        )}
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* Action Buttons Section */}
        <section className="mt-8 mb-8">
          <div className="bg-gradient-to-br from-gray-50 to-gray-100 rounded-2xl p-4 sm:p-6 shadow-lg border border-gray-200">
            <h3 className="text-center text-lg font-bold text-gray-800 mb-6">
              Quick Actions / छिटो कार्यहरू
            </h3>
            
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              {/* KM Record Button */}
              {kmList.length > 0 && (
                <button
                  onClick={() => setShowKmListModal(true)}
                  className="group relative overflow-hidden bg-gradient-to-r from-purple-600 to-purple-700 text-white rounded-xl p-4 hover:from-purple-700 hover:to-purple-800 transition-all duration-300 shadow-md hover:shadow-xl transform hover:-translate-y-1"
                >
                  <div className="absolute top-0 right-0 -mt-4 -mr-4 h-24 w-24 rounded-full bg-white opacity-10"></div>
                  <div className="relative">
                    <div className="text-3xl mb-2">📊</div>
                    <div className="font-bold text-base mb-1">Kilometer Record</div>
                    <div className="text-sm opacity-90">
                      {kmList.length} {kmList.length === 1 ? 'entry' : 'entries'}
                    </div>
                  </div>
                </button>
              )}
              
              {/* Fuel Bill Button */}
              <button
                onClick={handleOpenFuelBill}
                className="group relative overflow-hidden bg-gradient-to-r from-orange-600 to-orange-700 text-white rounded-xl p-4 hover:from-orange-700 hover:to-orange-800 transition-all duration-300 shadow-md hover:shadow-xl transform hover:-translate-y-1"
              >
                <div className="absolute top-0 right-0 -mt-4 -mr-4 h-24 w-24 rounded-full bg-white opacity-10"></div>
                <div className="relative">
                  <div className="text-3xl mb-2">⛽</div>
                  <div className="font-bold text-base mb-1">Generate Fuel Bill</div>
                  <div className="text-sm opacity-90">
                    Calculate consumption
                  </div>
                </div>
              </button>
              
              {/* PDF Download Button */}
              <button
                onClick={handleDownloadPDF}
                className="group relative overflow-hidden bg-gradient-to-r from-blue-600 to-blue-700 text-white rounded-xl p-4 hover:from-blue-700 hover:to-blue-800 transition-all duration-300 shadow-md hover:shadow-xl transform hover:-translate-y-1"
              >
                <div className="absolute top-0 right-0 -mt-4 -mr-4 h-24 w-24 rounded-full bg-white opacity-10"></div>
                <div className="relative">
                  <div className="text-3xl mb-2">📄</div>
                  <div className="font-bold text-base mb-1">Download Report</div>
                  <div className="text-sm opacity-90">
                    PDF format (up to today)
                  </div>
                </div>
              </button>
            </div>
          </div>
        </section>
      </main>

      {/* Toast Notification */}
      {toast.show && (
        <div className="fixed top-4 inset-x-4 sm:right-4 sm:left-auto sm:inset-x-auto z-50 animate-slide-in">
          <div className="bg-red-600 text-white px-4 py-3 sm:px-6 sm:py-4 rounded-lg shadow-2xl max-w-md mx-auto sm:mx-0">
            <div className="flex items-start gap-3">
              <svg className="w-6 h-6 flex-shrink-0 mt-0.5" fill="currentColor" viewBox="0 0 20 20">
                <path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zM8.707 7.293a1 1 0 00-1.414 1.414L8.586 10l-1.293 1.293a1 1 0 101.414 1.414L10 11.414l1.293 1.293a1 1 0 001.414-1.414L11.414 10l1.293-1.293a1 1 0 00-1.414-1.414L10 8.586 8.707 7.293z" clipRule="evenodd" />
              </svg>
              <div>
                <p className="font-bold text-lg mb-1">Invalid Date Selection</p>
                <p className="font-mukta text-base mb-2">{toast.nepaliMessage}</p>
                <p className="text-sm opacity-90">{toast.message}</p>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

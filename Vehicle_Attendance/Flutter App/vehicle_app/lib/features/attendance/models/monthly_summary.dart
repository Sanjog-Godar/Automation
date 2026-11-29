import '../../../core/config/app_constants.dart';
import 'attendance_log.dart';

/// Aggregated monthly summary calculations replicating Next.js `calculateMonthlySummary`.
class MonthlySummary {
  final int totalPresentDays;
  final int totalReplacementDays;
  final int totalExtraIncome;
  final int totalExtraTips;
  final int totalAdvanceReceived;
  final int totalKm;
  final int grossIncome;
  final int totalDeductions;
  final int netIncome;

  const MonthlySummary({
    required this.totalPresentDays,
    required this.totalReplacementDays,
    required this.totalExtraIncome,
    this.totalExtraTips = 0,
    this.totalAdvanceReceived = 0,
    required this.totalKm,
    required this.grossIncome,
    required this.totalDeductions,
    required this.netIncome,
  });

  /// Calculates monthly summary statistics from a list of attendance logs.
  /// Exactly mirrors `calculateMonthlySummary` in `lib/attendance.ts`:
  /// - Gross = Present * dailyWage + ExtraTrip
  /// - Deductions = Replace * replacementDeduction
  /// - Net = Gross - Deductions
  /// - KM is summed informatively (not part of salary / no TDS).
  /// - Advance received is summed for deduction on salary payout.
  factory MonthlySummary.calculate(
    List<AttendanceLog> logs, {
    int dailyWage = AppConstants.dailyWage,
    int replacementDeduction = AppConstants.replacementDeduction,
  }) {
    int totalPresentDays = 0;
    int totalReplacementDays = 0;
    int totalExtraIncome = 0;
    int totalExtraTips = 0;
    int totalAdvanceReceived = 0;
    int totalKm = 0;
    int totalDeductions = 0;

    for (final log in logs) {
      if (log.isUnselected) {
        continue;
      }

      if (log.status == AttendanceStatus.present) {
        totalPresentDays += 1;
      } else if (log.status == AttendanceStatus.absentReplacement) {
        totalReplacementDays += 1;
        totalDeductions += (log.replacementCost != null && log.replacementCost! >= 0)
            ? log.replacementCost!
            : replacementDeduction;
      }

      final tip = log.extraTipAmount ?? log.extraTripIncome;
      totalExtraIncome += log.extraTripIncome > 0 ? log.extraTripIncome : tip;
      totalExtraTips += tip;
      totalAdvanceReceived += log.advanceAmount;
      totalKm += log.kmTotal ?? 0;
    }

    final grossIncome = totalPresentDays * dailyWage + totalExtraIncome;
    final netIncome = grossIncome - totalDeductions;

    return MonthlySummary(
      totalPresentDays: totalPresentDays,
      totalReplacementDays: totalReplacementDays,
      totalExtraIncome: totalExtraIncome,
      totalExtraTips: totalExtraTips,
      totalAdvanceReceived: totalAdvanceReceived,
      totalKm: totalKm,
      grossIncome: grossIncome,
      totalDeductions: totalDeductions,
      netIncome: netIncome,
    );
  }
}

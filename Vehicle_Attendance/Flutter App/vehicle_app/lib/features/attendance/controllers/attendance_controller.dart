import 'dart:ui';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../../core/config/app_constants.dart';
import '../../../core/l10n/locale_provider.dart';
import '../../../core/services/toast_service.dart';
import '../../../core/utils/nepal_clock.dart';
import '../../../core/utils/nepali_calendar_helper.dart';
import '../models/attendance_log.dart';
import '../models/monthly_summary.dart';
import '../repositories/attendance_repository.dart';

/// State representation for monthly attendance dashboard.
class AttendanceState {
  final int currentYear;
  final int currentMonthIndex; // 0-based: 0 (Baisakh) to 11 (Chaitra)
  final List<AttendanceLog> logs;
  final bool isLoading;
  final String? errorMessage;
  final Set<String> savingDates;

  const AttendanceState({
    required this.currentYear,
    required this.currentMonthIndex,
    this.logs = const [],
    this.isLoading = false,
    this.errorMessage,
    this.savingDates = const {},
  });

  bool isSaving(String logDate) => savingDates.contains(logDate);

  MonthlySummary get summary => MonthlySummary.calculate(logs);

  AttendanceLog? findByDate(String logDate) {
    for (final log in logs) {
      if (log.logDate == logDate) return log;
    }
    return null;
  }

  AttendanceState copyWith({
    int? currentYear,
    int? currentMonthIndex,
    List<AttendanceLog>? logs,
    bool? isLoading,
    String? errorMessage,
    Set<String>? savingDates,
  }) {
    return AttendanceState(
      currentYear: currentYear ?? this.currentYear,
      currentMonthIndex: currentMonthIndex ?? this.currentMonthIndex,
      logs: logs ?? this.logs,
      isLoading: isLoading ?? this.isLoading,
      errorMessage: errorMessage,
      savingDates: savingDates ?? this.savingDates,
    );
  }
}

final attendanceControllerProvider =
    NotifierProvider<AttendanceController, AttendanceState>(AttendanceController.new);

/// Riverpod controller managing attendance state, optimistic mutations,
/// single-date rollback, and BS month transitions.
class AttendanceController extends Notifier<AttendanceState> {
  late AttendanceRepository _repository;
  late ToastService _toastService;

  @override
  AttendanceState build() {
    _repository = ref.watch(attendanceRepositoryProvider);
    _toastService = ref.watch(toastServiceProvider);

    final currentNepali = NepaliCalendarHelper.getCurrentNepaliYearMonth();

    return AttendanceState(
      currentYear: currentNepali.year,
      currentMonthIndex: currentNepali.monthIndex,
      isLoading: false,
    );
  }

  /// Loads attendance logs for a specific BS year and monthIndex (0-11).
  Future<void> loadMonth(int year, int monthIndex) async {
    state = state.copyWith(
      currentYear: year,
      currentMonthIndex: monthIndex,
      isLoading: true,
      errorMessage: null,
    );

    try {
      final rawLogs = await _repository.fetchMonthLogs(year, monthIndex);
      final logs = resolveReplaceAvgKmLogs(rawLogs);
      state = state.copyWith(
        logs: logs,
        isLoading: false,
      );
    } catch (e) {
      state = state.copyWith(
        isLoading: false,
        errorMessage: e.toString(),
      );
      _toastService.showError(
        'Failed to load attendance: $e',
        nepaliMessage: 'उपस्थिति लोड गर्न सकिएन',
      );
    }
  }

  /// Navigates to previous BS month.
  Future<void> previousMonth() async {
    final prev = NepaliCalendarHelper.previousMonth(
      state.currentYear,
      state.currentMonthIndex,
    );
    await loadMonth(prev.year, prev.monthIndex);
  }

  /// Navigates to next BS month.
  Future<void> nextMonth() async {
    final next = NepaliCalendarHelper.nextMonth(
      state.currentYear,
      state.currentMonthIndex,
    );
    await loadMonth(next.year, next.monthIndex);
  }

  /// Handles status selection or change for a specific day.
  ///
  /// - If status is already selected, it cannot be unticked (prevents accidental deletion of attendance & KM).
  /// - Upserts status while strictly preserving entered KM, advance payment, and extra tips.
  /// - Rollback on error affects ONLY the mutated date.
  Future<void> changeStatus(String logDate, AttendanceStatus newStatus) async {
    if (NepalClock.isFuture(logDate)) {
      _toastService.showError(
        'You cannot mark attendance for future dates',
        nepaliMessage: 'भविष्यको मिति चयन गर्न सकिँदैन',
      );
      return;
    }

    final index = state.logs.indexWhere((l) => l.logDate == logDate);
    if (index == -1) return;

    final oldLog = state.logs[index];

    // Once ticked, a status button cannot be unticked
    if (!oldLog.isUnselected && oldLog.status == newStatus) {
      return;
    }

    int? nextKmStart = oldLog.kmStart;
    int? nextKmEnd = oldLog.kmEnd;
    int? nextKmTotal = oldLog.kmTotal;
    int? nextReplacementCost = oldLog.replacementCost;
    bool clearKm = false;
    bool clearReplacementCost = false;
    int? autoFilledAvgKm;

    if (newStatus == AttendanceStatus.absentReplacement) {
      nextReplacementCost ??= AppConstants.replacementDeduction;
      if (nextKmTotal == null || nextKmTotal <= 0) {
        final avgKm = calculateAlternatingAvgKm(state.logs, logDate);
        if (avgKm != null && avgKm > 0) {
          nextKmStart = null;
          nextKmEnd = null;
          nextKmTotal = avgKm;
          autoFilledAvgKm = avgKm;
        }
      }
    } else {
      clearReplacementCost = true;
      nextReplacementCost = null;
      if (oldLog.isAutoCalculatedReplaceKm) {
        clearKm = true;
        nextKmStart = null;
        nextKmEnd = null;
        nextKmTotal = null;
      }
    }

    // Upsert status while strictly preserving entered KM, advance, and tips
    final updatedLog = oldLog.copyWith(
      status: newStatus,
      extraTripIncome: oldLog.extraTripIncome,
      extraTipAmount: oldLog.extraTipAmount,
      extraTipNote: oldLog.extraTipNote,
      kmStart: nextKmStart,
      kmEnd: nextKmEnd,
      kmTotal: nextKmTotal,
      replacementCost: nextReplacementCost,
      clearKm: clearKm,
      clearReplacementCost: clearReplacementCost,
      advanceAmount: oldLog.advanceAmount,
      advanceNote: oldLog.advanceNote,
      isUnselected: false,
    );

    _replaceLogAtIndex(index, updatedLog, logDate, isSaving: true);

    try {
      final savedLog = await _repository.upsertAttendance(updatedLog);
      _replaceLogAtIndex(index, savedLog, logDate, isSaving: false);
      if (autoFilledAvgKm != null) {
        _toastService.showSuccess(
          'Auto-calculated Replace KM: $autoFilledAvgKm km',
          nepaliMessage: 'सट्टा दिनको औसत कि.मि.: $autoFilledAvgKm km थपियो',
        );
      }
    } catch (e) {
      // Rollback ONLY this date
      _replaceLogAtIndex(index, oldLog, logDate, isSaving: false);
      _toastService.showError(
        'Save failed: $e',
        nepaliMessage: 'सेभ गर्दा समस्या आयो',
      );
    }
  }

  /// Calculates alternating-day average KM within the same BS month for a Replace date.
  static int? calculateAlternatingAvgKm(List<AttendanceLog> monthLogs, String targetLogDate) {
    final targetIndex = monthLogs.indexWhere((l) => l.logDate == targetLogDate);
    if (targetIndex < 0) return null;

    int sum = 0;
    int count = 0;
    for (int i = targetIndex - 2; i >= 0; i -= 2) {
      final km = monthLogs[i].kmTotal;
      if (km != null && km > 0) {
        sum += km;
        count += 1;
      }
    }

    if (count == 0) return null;
    return (sum / count).round();
  }

  /// Dynamically resolves missing KM on any Replace day using the alternating-day month average.
  static List<AttendanceLog> resolveReplaceAvgKmLogs(List<AttendanceLog> logs) {
    return logs.map((log) {
      if (!log.isUnselected &&
          log.status == AttendanceStatus.absentReplacement &&
          (log.kmTotal == null || log.kmTotal! <= 0)) {
        final avgKm = calculateAlternatingAvgKm(logs, log.logDate);
        if (avgKm != null && avgKm > 0) {
          return log.copyWith(clearKm: true).copyWith(kmTotal: avgKm);
        }
      }
      return log;
    }).toList();
  }

  /// Updates the per-date replacement vehicle cost (only affects [logDate]).
  Future<void> updateReplacementCost(String logDate, int cost) async {
    if (cost < 0) {
      _toastService.showError(
        'Replacement price cannot be negative',
        nepaliMessage: 'रकम ऋणात्मक हुन सक्दैन',
      );
      return;
    }

    final index = state.logs.indexWhere((l) => l.logDate == logDate);
    if (index == -1) return;

    final oldLog = state.logs[index];
    final updatedLog = oldLog.copyWith(
      status: AttendanceStatus.absentReplacement,
      replacementCost: cost,
      isUnselected: false,
    );

    _replaceLogAtIndex(index, updatedLog, logDate, isSaving: true);

    try {
      final savedLog = await _repository.upsertAttendance(updatedLog);
      _replaceLogAtIndex(index, savedLog, logDate, isSaving: false);
      _toastService.showSuccess(
        'Replacement price updated (Rs. $cost)',
        nepaliMessage: 'सट्टा गाडीको भाडा सुरक्षित गरियो',
      );
    } catch (e) {
      _replaceLogAtIndex(index, oldLog, logDate, isSaving: false);
      _toastService.showError(
        'Failed to save replacement price: $e',
        nepaliMessage: 'सट्टा भाडा सेभ गर्न समस्या आयो',
      );
    }
  }

  /// Updates extra tip amount and location note for a day.
  /// Synchronizes directly with the website's `extra_tip_amount` and `extra_tip_note` fields.
  Future<void> updateExtraTip({
    required String logDate,
    required int amount,
    String? note,
  }) async {
    final index = state.logs.indexWhere((l) => l.logDate == logDate);
    if (index == -1) return;

    final oldLog = state.logs[index];
    final updatedLog = oldLog.copyWith(
      extraTipAmount: amount,
      extraTipNote: (note != null && note.trim().isNotEmpty) ? note.trim() : null,
      extraTripIncome: amount,
      isUnselected: false,
    );

    _replaceLogAtIndex(index, updatedLog, logDate, isSaving: true);

    try {
      final savedLog = await _repository.upsertAttendance(updatedLog);
      _replaceLogAtIndex(index, savedLog, logDate, isSaving: false);
      _toastService.showSuccess(
        'Extra tip saved',
        nepaliMessage: 'अतिरिक्त टिप सुरक्षित गरियो',
      );
    } catch (e) {
      _replaceLogAtIndex(index, oldLog, logDate, isSaving: false);
      _toastService.showError(
        'Failed to save extra tip: $e',
        nepaliMessage: 'अतिरिक्त टिप सुरक्षित गर्न सकिएन',
      );
    }
  }

  /// Backward-compatible alias for updateExtraTip.
  Future<void> updateExtraTrip(String logDate, int extraTrip) async {
    await updateExtraTip(logDate: logDate, amount: extraTrip);
  }

  /// Updates advance / partial salary payment received from company for a day.
  Future<void> updateAdvancePayment({
    required String logDate,
    required int amount,
    String? note,
  }) async {
    final index = state.logs.indexWhere((l) => l.logDate == logDate);
    if (index == -1) return;

    final oldLog = state.logs[index];
    final updatedLog = oldLog.copyWith(
      advanceAmount: amount,
      advanceNote: (note != null && note.trim().isNotEmpty) ? note.trim() : null,
      isUnselected: false,
    );

    _replaceLogAtIndex(index, updatedLog, logDate, isSaving: true);

    try {
      final savedLog = await _repository.upsertAttendance(updatedLog);
      _replaceLogAtIndex(index, savedLog, logDate, isSaving: false);
      _toastService.showSuccess(
        'Advance payment saved',
        nepaliMessage: 'पेश्की रकम सुरक्षित गरियो',
      );
    } catch (e) {
      _replaceLogAtIndex(index, oldLog, logDate, isSaving: false);
      _toastService.showError(
        'Failed to save advance payment: $e',
        nepaliMessage: 'पेश्की रकम सुरक्षित गर्न सकिएन',
      );
    }
  }

  /// Updates odometer KM readings (start, end, and computed total).
  Future<void> updateKm(String logDate, int startKm, int endKm) async {
    if (endKm < startKm) {
      _toastService.showError(
        'Ending KM cannot be less than Starting KM',
        nepaliMessage: 'अन्तिम किलोमिटर सुरुभन्दा कम हुन सक्दैन',
      );
      return;
    }

    final index = state.logs.indexWhere((l) => l.logDate == logDate);
    if (index == -1) return;

    final oldLog = state.logs[index];
    final totalKm = endKm - startKm;

    final updatedLog = oldLog.copyWith(
      kmStart: startKm,
      kmEnd: endKm,
      kmTotal: totalKm,
    );

    _replaceLogAtIndex(index, updatedLog, logDate, isSaving: true);

    try {
      final savedLog = await _repository.upsertAttendance(updatedLog);
      _replaceLogAtIndex(index, savedLog, logDate, isSaving: false);
      _toastService.showSuccess(
        'KM entry saved ($totalKm km)',
        nepaliMessage: 'किलोमिटर सुरक्षित गरियो',
      );
    } catch (e) {
      _replaceLogAtIndex(index, oldLog, logDate, isSaving: false);
      _toastService.showError(
        'Failed to save KM: $e',
        nepaliMessage: 'किलोमिटर सेभ गर्न समस्या आयो',
      );
    }
  }

  void _replaceLogAtIndex(
    int index,
    AttendanceLog newLog,
    String logDate, {
    required bool isSaving,
  }) {
    final updatedLogs = List<AttendanceLog>.from(state.logs);
    updatedLogs[index] = newLog;
    final resolvedLogs = resolveReplaceAvgKmLogs(updatedLogs);

    final updatedSavingDates = Set<String>.from(state.savingDates);
    if (isSaving) {
      updatedSavingDates.add(logDate);
    } else {
      updatedSavingDates.remove(logDate);
    }

    state = state.copyWith(
      logs: resolvedLogs,
      savingDates: updatedSavingDates,
    );
  }

  void _removeSavingDate(String logDate) {
    final updatedSavingDates = Set<String>.from(state.savingDates)..remove(logDate);
    state = state.copyWith(savingDates: updatedSavingDates);
  }
}

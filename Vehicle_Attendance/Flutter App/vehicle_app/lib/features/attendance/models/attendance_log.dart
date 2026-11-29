import '../../../core/config/app_constants.dart';

/// Represents the attendance status of a vehicle for a given day.
enum AttendanceStatus {
  present,
  absentHoliday,
  absentReplacement;

  String toApiValue() {
    switch (this) {
      case AttendanceStatus.present:
        return 'present';
      case AttendanceStatus.absentHoliday:
        return 'absent_holiday';
      case AttendanceStatus.absentReplacement:
        return 'absent_replacement';
    }
  }

  static AttendanceStatus fromApiValue(String? value) {
    switch (value) {
      case 'present':
        return AttendanceStatus.present;
      case 'absent_replacement':
        return AttendanceStatus.absentReplacement;
      case 'absent_holiday':
      default:
        return AttendanceStatus.absentHoliday;
    }
  }

  String get displayName {
    switch (this) {
      case AttendanceStatus.present:
        return 'Present';
      case AttendanceStatus.absentHoliday:
        return 'Holiday';
      case AttendanceStatus.absentReplacement:
        return 'Replace';
    }
  }

  String get nepaliDisplayName {
    switch (this) {
      case AttendanceStatus.present:
        return 'उपस्थित';
      case AttendanceStatus.absentHoliday:
        return 'विदा';
      case AttendanceStatus.absentReplacement:
        return 'सट्टा';
    }
  }
}

/// Domain entity representing a daily vehicle attendance log.
class AttendanceLog {
  final String logDate; // YYYY-MM-DD
  final AttendanceStatus status;
  final int extraTripIncome;
  final int? extraTipAmount;
  final String? extraTipNote;
  final int advanceAmount;
  final String? advanceNote;
  final int? kmStart;
  final int? kmEnd;
  final int? kmTotal;
  final int? replacementCost;
  final bool isUnselected;

  const AttendanceLog({
    required this.logDate,
    required this.status,
    this.extraTripIncome = 0,
    this.extraTipAmount,
    this.extraTipNote,
    this.advanceAmount = 0,
    this.advanceNote,
    this.kmStart,
    this.kmEnd,
    this.kmTotal,
    this.replacementCost,
    this.isUnselected = false,
  });

  /// Effective tip amount, prioritizing extraTipAmount and falling back to extraTripIncome.
  int get effectiveTipAmount => extraTipAmount ?? extraTripIncome;

  /// Effective replacement deduction for this date (defaults to AppConstants.replacementDeduction = 3000).
  int get effectiveReplacementCost {
    if (status != AttendanceStatus.absentReplacement) return 0;
    return (replacementCost != null && replacementCost! >= 0)
        ? replacementCost!
        : AppConstants.replacementDeduction;
  }

  /// True when KM was auto-calculated for a Replace day from alternating-day average.
  bool get isAutoCalculatedReplaceKm =>
      !isUnselected &&
      status == AttendanceStatus.absentReplacement &&
      kmTotal != null &&
      kmTotal! > 0 &&
      (kmStart == null || kmStart == 0) &&
      (kmEnd == null || kmEnd == 0);

  /// Factory creating an unselected placeholder entry for a date
  /// matching Next.js `fullMonthLogs` initialization.
  factory AttendanceLog.unselectedPlaceholder(String dateStr) {
    return AttendanceLog(
      logDate: dateStr,
      status: AttendanceStatus.absentHoliday,
      extraTripIncome: 0,
      extraTipAmount: 0,
      extraTipNote: null,
      advanceAmount: 0,
      advanceNote: null,
      kmStart: null,
      kmEnd: null,
      kmTotal: null,
      replacementCost: null,
      isUnselected: true,
    );
  }

  factory AttendanceLog.fromJson(Map<String, dynamic> json) {
    final tipAmount = (json['extra_tip_amount'] as num?)?.toInt();
    final tripIncome = (json['extra_trip_income'] as num?)?.toInt() ?? 0;
    final advance = (json['advance_amount'] as num?)?.toInt() ?? 0;
    return AttendanceLog(
      logDate: json['log_date'] as String,
      status: AttendanceStatus.fromApiValue(json['status'] as String?),
      extraTripIncome: tripIncome,
      extraTipAmount: tipAmount ?? (tripIncome > 0 ? tripIncome : 0),
      extraTipNote: json['extra_tip_note'] as String?,
      advanceAmount: advance,
      advanceNote: json['advance_note'] as String?,
      kmStart: (json['km_start'] as num?)?.toInt(),
      kmEnd: (json['km_end'] as num?)?.toInt(),
      kmTotal: (json['km_total'] as num?)?.toInt(),
      replacementCost: (json['replacement_cost'] as num?)?.toInt(),
      isUnselected: false,
    );
  }

  Map<String, dynamic> toJson() {
    final tip = extraTipAmount ?? extraTripIncome;
    return {
      'log_date': logDate,
      'status': status.toApiValue(),
      'extra_trip_income': extraTripIncome > 0 ? extraTripIncome : tip,
      'extra_tip_amount': tip,
      'extra_tip_note': extraTipNote,
      'advance_amount': advanceAmount,
      'advance_note': advanceNote,
      'km_start': kmStart,
      'km_end': kmEnd,
      'km_total': kmTotal,
      'replacement_cost': replacementCost,
    };
  }

  AttendanceLog copyWith({
    String? logDate,
    AttendanceStatus? status,
    int? extraTripIncome,
    int? extraTipAmount,
    String? extraTipNote,
    int? advanceAmount,
    String? advanceNote,
    int? kmStart,
    int? kmEnd,
    int? kmTotal,
    int? replacementCost,
    bool clearKm = false,
    bool clearReplacementCost = false,
    bool? isUnselected,
  }) {
    return AttendanceLog(
      logDate: logDate ?? this.logDate,
      status: status ?? this.status,
      extraTripIncome: extraTripIncome ?? this.extraTripIncome,
      extraTipAmount: extraTipAmount ?? this.extraTipAmount,
      extraTipNote: extraTipNote ?? this.extraTipNote,
      advanceAmount: advanceAmount ?? this.advanceAmount,
      advanceNote: advanceNote ?? this.advanceNote,
      kmStart: clearKm ? null : (kmStart ?? this.kmStart),
      kmEnd: clearKm ? null : (kmEnd ?? this.kmEnd),
      kmTotal: clearKm ? null : (kmTotal ?? this.kmTotal),
      replacementCost: clearReplacementCost ? null : (replacementCost ?? this.replacementCost),
      isUnselected: isUnselected ?? this.isUnselected,
    );
  }

  @override
  String toString() =>
      'AttendanceLog(date: $logDate, status: ${status.name}, isUnselected: $isUnselected, extraTrip: $extraTripIncome, extraTip: $extraTipAmount, note: $extraTipNote, advance: $advanceAmount, km: $kmTotal)';
}


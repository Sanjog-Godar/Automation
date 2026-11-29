import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../../../core/config/app_constants.dart';
import '../../../core/l10n/formatters.dart';
import '../../../core/theme/app_colors.dart';
import '../../../core/utils/nepal_clock.dart';
import '../../../l10n/app_localizations.dart';
import '../models/attendance_log.dart';

/// Modal bottom sheet displaying detailed attendance status, KM entry,
/// and extra trips for a specific day. Fully localized with strict single-language rendering.
class DayDetailsBottomSheet extends StatefulWidget {
  final int dayNumber;
  final int bsYear;
  final int bsMonthIndex;
  final AttendanceLog log;
  final bool isSaving;
  final void Function(String logDate, AttendanceStatus newStatus) onStatusChange;
  final void Function(AttendanceLog log) onOpenKm;
  final void Function(AttendanceLog log)? onOpenExtraTrip;
  final void Function(AttendanceLog log)? onOpenReplaceCost;

  const DayDetailsBottomSheet({
    super.key,
    required this.dayNumber,
    required this.bsYear,
    required this.bsMonthIndex,
    required this.log,
    required this.isSaving,
    required this.onStatusChange,
    required this.onOpenKm,
    this.onOpenExtraTrip,
    this.onOpenReplaceCost,
  });

  static Future<void> show({
    required BuildContext context,
    required int dayNumber,
    required int bsYear,
    required int bsMonthIndex,
    required AttendanceLog log,
    required bool isSaving,
    required void Function(String logDate, AttendanceStatus newStatus) onStatusChange,
    required void Function(AttendanceLog log) onOpenKm,
    void Function(AttendanceLog log)? onOpenExtraTrip,
    void Function(AttendanceLog log)? onOpenReplaceCost,
  }) {
    return showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (ctx) => DayDetailsBottomSheet(
        dayNumber: dayNumber,
        bsYear: bsYear,
        bsMonthIndex: bsMonthIndex,
        log: log,
        isSaving: isSaving,
        onStatusChange: onStatusChange,
        onOpenKm: onOpenKm,
        onOpenExtraTrip: onOpenExtraTrip,
        onOpenReplaceCost: onOpenReplaceCost,
      ),
    );
  }

  @override
  State<DayDetailsBottomSheet> createState() => _DayDetailsBottomSheetState();
}

class _DayDetailsBottomSheetState extends State<DayDetailsBottomSheet> {
  late AttendanceLog _currentLog;

  @override
  void initState() {
    super.initState();
    _currentLog = widget.log;
  }

  @override
  void didUpdateWidget(covariant DayDetailsBottomSheet oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.log != oldWidget.log) {
      setState(() {
        _currentLog = widget.log;
      });
    }
  }

  void _handleStatusSelect(AttendanceStatus status) {
    // Once ticked, a status button cannot be unticked
    if (!_currentLog.isUnselected && _currentLog.status == status) {
      return;
    }

    HapticFeedback.lightImpact();
    widget.onStatusChange(_currentLog.logDate, status);

    final bool hadKm = _currentLog.kmTotal != null && _currentLog.kmTotal! > 0;

    setState(() {
      _currentLog = _currentLog.copyWith(
        status: status,
        isUnselected: false,
      );
    });

    // If marked Present and KM is not yet entered, prompt for Odometer KM
    if (status == AttendanceStatus.present && !hadKm) {
      Navigator.pop(context);
      widget.onOpenKm(_currentLog);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final locale = Localizations.localeOf(context);
    final isNepali = locale.languageCode == 'ne';

    final adDate = NepalClock.parseDate(_currentLog.logDate);
    final dayOfWeek = adDate.weekday % 7; // 0=Sun ... 6=Sat

    final bsMonth = AppFormatters.bsMonthName(widget.bsMonthIndex, locale);
    final bsDayStr = AppFormatters.formatNumber(widget.dayNumber, locale);
    final weekdayStr = AppFormatters.weekdayName(dayOfWeek, locale, full: true);
    final adDateStr = AppFormatters.formatAdDate(adDate, locale, fullMonth: false);

    final isToday = _currentLog.logDate == NepalClock.todayDateString();
    final isPast = NepalClock.isPast(_currentLog.logDate);
    final isMissingStatus = isPast && _currentLog.isUnselected;
    final isMissingKm = isPast &&
        !_currentLog.isUnselected &&
        _currentLog.status == AttendanceStatus.present &&
        (_currentLog.kmTotal == null || _currentLog.kmTotal! <= 0);

    final isPresent = _currentLog.status == AttendanceStatus.present && !_currentLog.isUnselected;
    final isHoliday = _currentLog.status == AttendanceStatus.absentHoliday && !_currentLog.isUnselected;
    final isReplace = _currentLog.status == AttendanceStatus.absentReplacement && !_currentLog.isUnselected;

    final tipAmount = _currentLog.effectiveTipAmount;
    final hasTip = tipAmount > 0;
    final tipNote = _currentLog.extraTipNote;
    final tipSubtitle = (hasTip && tipNote != null && tipNote.trim().isNotEmpty)
        ? tipNote.trim()
        : l10n.day_sheet_extraTripSubtitle;

    return Container(
      decoration: const BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
        boxShadow: [
          BoxShadow(
            color: AppColors.shadow,
            blurRadius: 16,
            offset: Offset(0, -4),
          ),
        ],
      ),
      padding: const EdgeInsets.fromLTRB(20, 14, 20, 28),
      child: SafeArea(
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Drag Handle
              Center(
                child: Container(
                  width: 40,
                  height: 4,
                  decoration: BoxDecoration(
                    color: AppColors.border,
                    borderRadius: BorderRadius.circular(2),
                  ),
                ),
              ),
              const SizedBox(height: 14),

              // Header: Selected-date card
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                decoration: BoxDecoration(
                  color: AppColors.primary,
                  borderRadius: BorderRadius.circular(16),
                  boxShadow: const [
                    BoxShadow(
                      color: AppColors.shadow,
                      blurRadius: 8,
                      offset: Offset(0, 2),
                    ),
                  ],
                ),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: [
                              Flexible(
                                child: Text(
                                  '$bsDayStr $bsMonth, $weekdayStr',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontFamily: 'Mukta',
                                    fontSize: 16.5,
                                    fontWeight: FontWeight.bold,
                                    color: Colors.white,
                                    height: 1.1,
                                  ),
                                ),
                              ),
                              if (isToday) ...[
                                const SizedBox(width: 8),
                                Container(
                                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                                  decoration: BoxDecoration(
                                    color: Colors.white.withValues(alpha: 0.25),
                                    borderRadius: BorderRadius.circular(6),
                                  ),
                                  child: Text(
                                    l10n.calendar_legend_today.toUpperCase(),
                                    style: const TextStyle(
                                      color: Colors.white,
                                      fontSize: 10,
                                      fontWeight: FontWeight.bold,
                                    ),
                                  ),
                                ),
                              ],
                            ],
                          ),
                          const SizedBox(height: 3),
                          Text(
                            '$weekdayStr, $adDateStr',
                            style: const TextStyle(
                              fontSize: 12.5,
                              color: Colors.white70,
                            ),
                          ),
                        ],
                      ),
                    ),
                    IconButton(
                      visualDensity: VisualDensity.compact,
                      icon: const Icon(Icons.close_rounded, size: 22, color: Colors.white70),
                      onPressed: () => Navigator.pop(context),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 14),

              // Inline Missing Data Warnings
              if (isMissingStatus) ...[
                Container(
                  key: const Key('sheet_missing_status_warning'),
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                  decoration: BoxDecoration(
                    color: AppColors.missingStatusBg,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AppColors.missingStatusBorder),
                  ),
                  child: Row(
                    children: [
                      const Icon(Icons.warning_amber_rounded, size: 18, color: AppColors.missingStatus),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          l10n.day_sheet_missingStatusAlert,
                          style: const TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w600,
                            color: AppColors.missingStatus,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 12),
              ] else if (isMissingKm) ...[
                Container(
                  key: const Key('sheet_missing_km_warning'),
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                  decoration: BoxDecoration(
                    color: AppColors.missingKmBg,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AppColors.missingKmBorder),
                  ),
                  child: Row(
                    children: [
                      const Icon(Icons.warning_amber_rounded, size: 18, color: AppColors.missingKm),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          l10n.day_sheet_missingKmAlert,
                          style: const TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w600,
                            color: AppColors.missingKm,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 12),
              ],

              // Section Label
              Text(
                l10n.day_sheet_attendanceStatusTitle,
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.bold,
                  color: AppColors.textPrimary,
                ),
              ),
              const SizedBox(height: 8),

              // Three Segmented Status Buttons (P / H / R)
              Row(
                children: [
                  _buildStatusButton(
                    context: context,
                    key: const Key('sheet_status_btn_present'),
                    icon: Icons.check_circle_rounded,
                    label: l10n.status_present,
                    subtext: AppFormatters.formatCurrency(AppConstants.dailyWage, locale),
                    isActive: isPresent,
                    activeColor: AppColors.present,
                    activeBg: AppColors.presentBg,
                    onTap: () => _handleStatusSelect(AttendanceStatus.present),
                  ),
                  const SizedBox(width: 8),
                  _buildStatusButton(
                    context: context,
                    key: const Key('sheet_status_btn_holiday'),
                    icon: Icons.beach_access_rounded,
                    label: l10n.status_holiday,
                    subtext: l10n.status_holidaySubtitle,
                    isActive: isHoliday,
                    activeColor: AppColors.holiday,
                    activeBg: AppColors.holidayBg,
                    onTap: () => _handleStatusSelect(AttendanceStatus.absentHoliday),
                  ),
                  const SizedBox(width: 8),
                  _buildStatusButton(
                    context: context,
                    key: const Key('sheet_status_btn_replace'),
                    icon: Icons.swap_horiz_rounded,
                    label: l10n.status_replace,
                    subtext: '-${AppFormatters.formatCurrency(isReplace ? _currentLog.effectiveReplacementCost : AppConstants.replacementDeduction, locale)}',
                    isActive: isReplace,
                    activeColor: AppColors.replacement,
                    activeBg: AppColors.replacementBg,
                    onTap: () => _handleStatusSelect(AttendanceStatus.absentReplacement),
                  ),
                ],
              ),
              const SizedBox(height: 16),

              // Records & Modals Section (KM, Extra Trip)
              Text(
                l10n.day_sheet_detailsRecordsTitle,
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.bold,
                  color: AppColors.textPrimary,
                ),
              ),
              const SizedBox(height: 8),

              // Odometer KM Button
              _buildActionRow(
                context: context,
                icon: Icons.speed_rounded,
                iconColor: _currentLog.isAutoCalculatedReplaceKm ? AppColors.error : AppColors.primary,
                title: _currentLog.kmTotal != null && _currentLog.kmTotal! > 0
                    ? _currentLog.isAutoCalculatedReplaceKm
                        ? '${AppFormatters.formatUnit(_currentLog.kmTotal!, 'km', locale)} (${isNepali ? "सट्टा औसत" : "Replace Avg"})'
                        : '${AppFormatters.formatUnit(_currentLog.kmTotal!, 'km', locale)} (${AppFormatters.formatNumber(_currentLog.kmStart ?? 0, locale)} - ${AppFormatters.formatNumber(_currentLog.kmEnd ?? 0, locale)})'
                    : l10n.day_sheet_enterKmTitle,
                subtitle: null,
                buttonText: _currentLog.kmTotal != null && _currentLog.kmTotal! > 0 ? l10n.common_edit : l10n.common_add,
                buttonColor: _currentLog.isAutoCalculatedReplaceKm ? AppColors.error : AppColors.primary,
                isEnabled: isPresent || isReplace,
                onTap: (isPresent || isReplace)
                    ? () {
                        Navigator.pop(context);
                        widget.onOpenKm(_currentLog);
                      }
                    : null,
              ),
              const SizedBox(height: 8),

              // Replacement Price Row (Only when Replace is active)
              if (isReplace && widget.onOpenReplaceCost != null) ...[
                _buildActionRow(
                  context: context,
                  icon: Icons.currency_rupee_rounded,
                  iconColor: AppColors.replacement,
                  title: isNepali
                      ? 'सट्टा भाडा: ${AppFormatters.formatCurrency(_currentLog.effectiveReplacementCost, locale)}'
                      : 'Replace Price: ${AppFormatters.formatCurrency(_currentLog.effectiveReplacementCost, locale)}',
                  subtitle: null,
                  buttonText: l10n.common_edit,
                  buttonColor: AppColors.replacement,
                  isEnabled: true,
                  onTap: () {
                    Navigator.pop(context);
                    widget.onOpenReplaceCost!(_currentLog);
                  },
                ),
                const SizedBox(height: 8),
              ],

              // Extra Tip (Available regardless of status)
              if (widget.onOpenExtraTrip != null) ...[
                _buildActionRow(
                  context: context,
                  icon: Icons.add_circle_outline_rounded,
                  iconColor: AppColors.present,
                  title: hasTip
                      ? '${l10n.trip_dialog_title}: ${AppFormatters.formatCurrency(tipAmount, locale)}'
                      : l10n.day_sheet_extraTripTitle,
                  subtitle: hasTip ? tipSubtitle : null,
                  buttonText: hasTip ? l10n.common_edit : l10n.common_add,
                  buttonColor: AppColors.present,
                  isEnabled: true,
                  onTap: () {
                    Navigator.pop(context);
                    widget.onOpenExtraTrip!(_currentLog);
                  },
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildStatusButton({
    required BuildContext context,
    required Key key,
    required IconData icon,
    required String label,
    required String subtext,
    required bool isActive,
    required Color activeColor,
    required Color activeBg,
    required VoidCallback onTap,
  }) {
    return Expanded(
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          key: key,
          onTap: onTap,
          borderRadius: BorderRadius.circular(14),
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 180),
            constraints: const BoxConstraints(minHeight: 70),
            padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 4),
            decoration: BoxDecoration(
              color: isActive ? activeColor : const Color(0xFFF1F5F9),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(
                color: isActive ? activeColor : const Color(0xFFCBD5E1),
                width: isActive ? 2.5 : 1.5,
              ),
              boxShadow: [
                BoxShadow(
                  color: isActive ? activeColor.withValues(alpha: 0.38) : Colors.black.withValues(alpha: 0.05),
                  blurRadius: isActive ? 8 : 4,
                  offset: isActive ? const Offset(0, 3) : const Offset(0, 2),
                ),
              ],
            ),
            child: Stack(
              children: [
                Positioned(
                  top: 2,
                  right: 4,
                  child: Container(
                    width: 16,
                    height: 16,
                    decoration: BoxDecoration(
                      color: isActive ? Colors.white : Colors.transparent,
                      shape: BoxShape.circle,
                      border: Border.all(
                        color: isActive ? Colors.white : const Color(0xFF94A3B8),
                        width: 1.5,
                      ),
                    ),
                    child: isActive
                        ? Icon(
                            Icons.check_rounded,
                            size: 12,
                            color: activeColor,
                          )
                        : null,
                  ),
                ),
                Center(
                  child: Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      Icon(
                        icon,
                        size: 22,
                        color: isActive ? Colors.white : activeColor,
                      ),
                      const SizedBox(height: 4),
                      Text(
                        label,
                        style: TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.bold,
                          color: isActive ? Colors.white : AppColors.textPrimary,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        subtext,
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w600,
                          color: isActive ? Colors.white.withValues(alpha: 0.95) : AppColors.textMuted,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildActionRow({
    required BuildContext context,
    required IconData icon,
    required Color iconColor,
    required String title,
    required String? subtitle,
    required String buttonText,
    required Color buttonColor,
    required bool isEnabled,
    required VoidCallback? onTap,
  }) {
    return Container(
      decoration: BoxDecoration(
        color: isEnabled ? AppColors.surface : AppColors.background,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: isEnabled ? AppColors.border : AppColors.border.withValues(alpha: 0.5)),
      ),
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(14),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            child: Row(
              children: [
                Container(
                  width: 40,
                  height: 40,
                  decoration: BoxDecoration(
                    color: isEnabled ? buttonColor.withValues(alpha: 0.12) : AppColors.border,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  alignment: Alignment.center,
                  child: Icon(
                    icon,
                    size: 22,
                    color: isEnabled ? buttonColor : AppColors.textMuted,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        title,
                        style: TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.bold,
                          color: isEnabled ? AppColors.textPrimary : AppColors.textMuted,
                        ),
                      ),
                      if (subtitle != null && subtitle.isNotEmpty) ...[
                        const SizedBox(height: 2),
                        Text(
                          subtitle,
                          style: const TextStyle(
                            fontSize: 12,
                            color: AppColors.textMuted,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                const SizedBox(width: 10),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                  decoration: BoxDecoration(
                    color: isEnabled ? buttonColor : AppColors.border,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Text(
                    buttonText,
                    style: TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.bold,
                      color: isEnabled ? Colors.white : AppColors.textMuted,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

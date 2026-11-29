import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mocktail/mocktail.dart';
import 'package:vehicle_app/core/services/toast_service.dart';
import 'package:vehicle_app/core/utils/nepal_clock.dart';
import 'package:vehicle_app/features/attendance/controllers/attendance_controller.dart';
import 'package:vehicle_app/features/attendance/models/attendance_log.dart';
import 'package:vehicle_app/features/attendance/repositories/attendance_repository.dart';

class MockAttendanceRepository extends Mock implements AttendanceRepository {}
class MockToastService extends Mock implements ToastService {}

void main() {
  late MockAttendanceRepository mockRepository;
  late MockToastService mockToastService;

  setUpAll(() {
    registerFallbackValue(
      const AttendanceLog(
        logDate: '2026-01-15',
        status: AttendanceStatus.present,
      ),
    );
  });

  setUp(() {
    mockRepository = MockAttendanceRepository();
    mockToastService = MockToastService();
    // Fix test clock to 2026-01-15
    NepalClock.utcNow = () => DateTime.utc(2026, 1, 15, 6, 0, 0);
  });

  tearDown(() {
    NepalClock.reset();
  });

  ProviderContainer createContainer(List<AttendanceLog> initialLogs) {
    when(() => mockRepository.fetchMonthLogs(any(), any()))
        .thenAnswer((_) async => initialLogs);

    final container = ProviderContainer(
      overrides: [
        attendanceRepositoryProvider.overrideWithValue(mockRepository),
        toastServiceProvider.overrideWithValue(mockToastService),
      ],
    );
    addTearDown(container.dispose);
    return container;
  }

  group('AttendanceController Tests', () {
    test('Clicking same status on already selected day does NOT untick or delete, preserving KM', () async {
      final initialLogs = [
        const AttendanceLog(
          logDate: '2026-01-14',
          status: AttendanceStatus.present,
          kmStart: 1000,
          kmEnd: 1050,
          kmTotal: 50,
          extraTripIncome: 200,
          isUnselected: false,
        ),
        const AttendanceLog(
          logDate: '2026-01-15',
          status: AttendanceStatus.absentHoliday,
          isUnselected: false,
        ),
      ];

      final container = createContainer(initialLogs);
      final controller = container.read(attendanceControllerProvider.notifier);
      await controller.loadMonth(2082, 9);

      expect(container.read(attendanceControllerProvider).logs.length, 2);

      // Clicking present on an already-present day must NOT untick or delete
      await controller.changeStatus('2026-01-14', AttendanceStatus.present);

      final state = container.read(attendanceControllerProvider);
      expect(state.logs.length, 2);

      final day1 = state.logs[0];
      expect(day1.logDate, '2026-01-14');
      expect(day1.isUnselected, isFalse);
      expect(day1.status, AttendanceStatus.present);
      expect(day1.kmTotal, 50);
      expect(day1.kmStart, 1000);
      expect(day1.kmEnd, 1050);

      // deleteAttendance must NEVER be called
      verifyNever(() => mockRepository.deleteAttendance(any()));
    });

    test('Rollback on upsert failure restores ONLY the affected date without clobbering other dates', () async {
      final initialLogs = [
        const AttendanceLog(
          logDate: '2026-01-14',
          status: AttendanceStatus.present,
          kmStart: 1000,
          kmEnd: 1050,
          kmTotal: 50,
          extraTripIncome: 500,
          isUnselected: false,
        ),
        const AttendanceLog(
          logDate: '2026-01-15',
          status: AttendanceStatus.present,
          extraTripIncome: 0,
          isUnselected: false,
        ),
      ];

      when(() => mockRepository.upsertAttendance(any()))
          .thenThrow(Exception('Network timeout'));

      final container = createContainer(initialLogs);
      final controller = container.read(attendanceControllerProvider.notifier);
      await controller.loadMonth(2082, 9);

      await controller.changeStatus('2026-01-14', AttendanceStatus.absentHoliday);

      final state = container.read(attendanceControllerProvider);
      // Day 1 must be rolled back to original values
      final day1 = state.logs[0];
      expect(day1.status, AttendanceStatus.present);
      expect(day1.extraTripIncome, 500);
      expect(day1.kmTotal, 50);
      expect(day1.isUnselected, isFalse);

      // Day 2 must remain completely untouched
      final day2 = state.logs[1];
      expect(day2.status, AttendanceStatus.present);
      expect(day2.logDate, '2026-01-15');

      verify(() => mockToastService.showError(any(), nepaliMessage: any(named: 'nepaliMessage'))).called(1);
    });

    test('Changing status away from present preserves extraTripIncome and km', () async {
      final initialLogs = [
        const AttendanceLog(
          logDate: '2026-01-15',
          status: AttendanceStatus.present,
          extraTripIncome: 600,
          kmTotal: 75,
          isUnselected: false,
        ),
      ];

      when(() => mockRepository.upsertAttendance(any())).thenAnswer(
        (invocation) async => invocation.positionalArguments.first as AttendanceLog,
      );

      final container = createContainer(initialLogs);
      final controller = container.read(attendanceControllerProvider.notifier);
      await controller.loadMonth(2082, 9);

      await controller.changeStatus('2026-01-15', AttendanceStatus.absentReplacement);

      final state = container.read(attendanceControllerProvider);
      final updated = state.logs[0];
      expect(updated.status, AttendanceStatus.absentReplacement);
      expect(updated.extraTripIncome, 600); // Preserved!
      expect(updated.kmTotal, 75); // Preserved!
      expect(updated.isUnselected, isFalse);
    });

    test('Rejects attendance marking on future dates', () async {
      final initialLogs = [
        const AttendanceLog(
          logDate: '2026-01-20', // Future relative to 2026-01-15
          status: AttendanceStatus.absentHoliday,
          isUnselected: true,
        ),
      ];

      final container = createContainer(initialLogs);
      final controller = container.read(attendanceControllerProvider.notifier);
      await controller.loadMonth(2082, 9);

      await controller.changeStatus('2026-01-20', AttendanceStatus.present);

      // Repository must NEVER be called
      verifyNever(() => mockRepository.upsertAttendance(any()));
      verify(() => mockToastService.showError(
            'You cannot mark attendance for future dates',
            nepaliMessage: any(named: 'nepaliMessage'),
          )).called(1);
    });

    test('updateKm rejects if end KM is less than start KM', () async {
      final initialLogs = [
        const AttendanceLog(
          logDate: '2026-01-15',
          status: AttendanceStatus.present,
          isUnselected: false,
        ),
      ];

      final container = createContainer(initialLogs);
      final controller = container.read(attendanceControllerProvider.notifier);
      await controller.loadMonth(2082, 9);

      // Attempt to save 12500 end with 13000 start
      await controller.updateKm('2026-01-15', 13000, 12500);

      verifyNever(() => mockRepository.upsertAttendance(any()));
      verify(() => mockToastService.showError(
            'Ending KM cannot be less than Starting KM',
            nepaliMessage: any(named: 'nepaliMessage'),
          )).called(1);
    });

    test('updateExtraTip updates tip amount and location note seamlessly', () async {
      final initialLogs = [
        const AttendanceLog(
          logDate: '2026-01-15',
          status: AttendanceStatus.present,
          extraTripIncome: 0,
          kmTotal: 75,
          isUnselected: false,
        ),
      ];

      when(() => mockRepository.upsertAttendance(any())).thenAnswer(
        (invocation) async => invocation.positionalArguments.first as AttendanceLog,
      );

      final container = createContainer(initialLogs);
      final controller = container.read(attendanceControllerProvider.notifier);
      await controller.loadMonth(2082, 9);

      await controller.updateExtraTip(
        logDate: '2026-01-15',
        amount: 850,
        note: 'Evening market return, special trip',
      );

      final state = container.read(attendanceControllerProvider);
      final updated = state.logs[0];
      expect(updated.extraTipAmount, 850);
      expect(updated.extraTipNote, 'Evening market return, special trip');
      expect(updated.extraTripIncome, 850);
      expect(updated.effectiveTipAmount, 850);
      verify(() => mockToastService.showSuccess(
            'Extra tip saved',
            nepaliMessage: any(named: 'nepaliMessage'),
          )).called(1);
    });

    test('AttendanceController can be rebuilt/refreshed without LateInitializationError', () {
      final container = createContainer([]);
      // First read triggers build()
      expect(container.read(attendanceControllerProvider), isNotNull);

      // Refresh triggers build() again
      expect(() => container.refresh(attendanceControllerProvider), returnsNormally);
      expect(container.read(attendanceControllerProvider), isNotNull);
    });

    test('calculateAlternatingAvgKm averages alternating prior days in the month', () {
      // Days 1..7: day 1=80, day 2=100, day 3=Holiday(null), day 4=102, day 5=82, day 6=104, day 7=target
      final logs = [
        const AttendanceLog(logDate: '2026-01-01', status: AttendanceStatus.present, kmTotal: 80),
        const AttendanceLog(logDate: '2026-01-02', status: AttendanceStatus.present, kmTotal: 100),
        const AttendanceLog(logDate: '2026-01-03', status: AttendanceStatus.absentHoliday),
        const AttendanceLog(logDate: '2026-01-04', status: AttendanceStatus.present, kmTotal: 102),
        const AttendanceLog(logDate: '2026-01-05', status: AttendanceStatus.present, kmTotal: 82),
        const AttendanceLog(logDate: '2026-01-06', status: AttendanceStatus.present, kmTotal: 104),
        const AttendanceLog(logDate: '2026-01-07', status: AttendanceStatus.absentHoliday, isUnselected: true),
      ];

      // For day 7 (index 6): checks index 4 (82), index 2 (null - skipped), index 0 (80) => avg(82, 80) = 81
      final avg = AttendanceController.calculateAlternatingAvgKm(logs, '2026-01-07');
      expect(avg, 81);
    });

    test('updateReplacementCost updates only the target date without affecting other Replace dates', () async {
      final initialLogs = [
        const AttendanceLog(
          logDate: '2026-01-01',
          status: AttendanceStatus.absentReplacement,
          replacementCost: 3000,
          isUnselected: false,
        ),
        const AttendanceLog(
          logDate: '2026-01-02',
          status: AttendanceStatus.absentReplacement,
          replacementCost: 3000,
          isUnselected: false,
        ),
      ];

      when(() => mockRepository.upsertAttendance(any())).thenAnswer(
        (invocation) async => invocation.positionalArguments.first as AttendanceLog,
      );

      final container = createContainer(initialLogs);
      final controller = container.read(attendanceControllerProvider.notifier);
      await controller.loadMonth(2082, 9);

      await controller.updateReplacementCost('2026-01-01', 3500);

      final state = container.read(attendanceControllerProvider);
      expect(state.logs[0].effectiveReplacementCost, 3500);
      expect(state.logs[1].effectiveReplacementCost, 3000);
      expect(state.summary.totalDeductions, 6500);
    });
  });
}


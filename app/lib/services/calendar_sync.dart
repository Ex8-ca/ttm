import 'dart:async';
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';

/// Pushes the phone's calendar (read-only) to the user's own TTM server, so a conversation can be tied to the appointment it
/// happened during. Off until the user turns it on; the events go only to the server configured in Settings -> Server.
class CalendarSync with WidgetsBindingObserver {
  CalendarSync._();
  static final CalendarSync instance = CalendarSync._();

  static const _channel = MethodChannel('com.ttm/calendar');
  static const _enabledKey = 'ttm_calendar_sync';
  static const _lastKey = 'ttm_calendar_last_sync';
  static const _countKey = 'ttm_calendar_last_count';
  static const _daysBack = 3;
  static const _daysAhead = 14;
  static const _minGap = Duration(minutes: 5);

  bool _running = false;
  bool _started = false;
  final ValueNotifier<int> changes =
      ValueNotifier(0); // bumped after every sync attempt so the settings card can refresh

  bool get enabled => SharedPreferencesUtil().getBool(_enabledKey);
  DateTime? get lastSync {
    final ms = SharedPreferencesUtil().getInt(_lastKey);
    return ms == 0 ? null : DateTime.fromMillisecondsSinceEpoch(ms);
  }

  int get lastCount => SharedPreferencesUtil().getInt(_countKey);

  /// Begin syncing on resume and every 30 minutes while the app runs. Safe to call more than once.
  void start() {
    if (_started) return;
    _started = true;
    WidgetsBinding.instance.addObserver(this);
    Timer.periodic(const Duration(minutes: 30), (_) => sync());
    unawaited(sync());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) unawaited(sync());
  }

  Future<bool> hasPermission() async {
    try {
      return await _channel.invokeMethod<bool>('hasPermission') ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Ask for calendar access and turn syncing on. Returns false (and stays off) if the user says no.
  Future<bool> enable() async {
    final status = await Permission.calendarFullAccess.request();
    if (!status.isGranted) {
      await SharedPreferencesUtil().saveBool(_enabledKey, false);
      changes.value++;
      return false;
    }
    await SharedPreferencesUtil().saveBool(_enabledKey, true);
    await sync(force: true);
    return true;
  }

  Future<void> disable() async {
    await SharedPreferencesUtil().saveBool(_enabledKey, false);
    changes.value++;
  }

  /// Returns the number of events sent, or null when nothing was sent (off, no permission, too soon, offline).
  Future<int?> sync({bool force = false}) async {
    if (_running || !enabled || (Env.apiBaseUrl ?? '').isEmpty) return null;
    final last = lastSync;
    if (!force && last != null && DateTime.now().difference(last) < _minGap) return null;
    _running = true;
    try {
      if (!await hasPermission()) return null;
      final now = DateTime.now();
      final start = DateTime(now.year, now.month, now.day).subtract(const Duration(days: _daysBack));
      final end = DateTime(now.year, now.month, now.day).add(const Duration(days: _daysAhead + 1));
      final raw = await _channel.invokeMethod<List<dynamic>>('events', {
            'startMs': start.millisecondsSinceEpoch,
            'endMs': end.millisecondsSinceEpoch,
          }) ??
          const [];
      String iso(Object ms) => DateTime.fromMillisecondsSinceEpoch((ms as num).toInt(), isUtc: true).toIso8601String();
      final events = [
        for (final e in raw.cast<Map<dynamic, dynamic>>())
          {
            'event_id': e['event_id'],
            'title': e['title'],
            'start': iso(e['start_ms']),
            'end': iso(e['end_ms']),
            'all_day': e['all_day'] == true,
            'location': e['location'],
            'status': e['status'],
            'calendar': e['calendar'],
            'attendees': [
              for (final a in (e['attendees'] as List? ?? const []).cast<Map<dynamic, dynamic>>())
                {'name': a['name'], 'email': a['email']}
            ],
          }
      ];
      final r = await makeApiCall(
        url: '${Env.apiBaseUrl}v1/ttm/calendar/events',
        headers: {'Content-Type': 'application/json'},
        method: 'PUT',
        body: jsonEncode({
          'window_start': start.toUtc().toIso8601String(),
          'window_end': end.toUtc().toIso8601String(),
          'events': events,
        }),
        timeout: const Duration(seconds: 30),
      );
      if (r == null || r.statusCode != 200) return null;
      await SharedPreferencesUtil().saveInt(_lastKey, DateTime.now().millisecondsSinceEpoch);
      await SharedPreferencesUtil().saveInt(_countKey, events.length);
      return events.length;
    } catch (e) {
      debugPrint('CalendarSync: $e');
      return null;
    } finally {
      _running = false;
      changes.value++;
    }
  }
}

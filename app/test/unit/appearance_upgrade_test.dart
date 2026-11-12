import 'package:flutter/material.dart' show ThemeMode;
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/appearance_provider.dart';

/// TTM follows the phone (System) unless someone picked an appearance by hand. A value that still equals its migration
/// marker was handed out by an earlier default, not chosen, so it moves to System once; real choices are kept.
Future<SharedPreferences> _boot(Map<String, Object> initial) async {
  SharedPreferences.setMockInitialValues(initial);
  await SharedPreferencesUtil.init();
  return SharedPreferences.getInstance();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  tearDown(() => SharedPreferences.setMockInitialValues(<String, Object>{}));

  test('fresh install follows the phone and keeps doing so across launches', () async {
    var prefs = await _boot({});
    expect(prefs.getString(SharedPreferencesUtil.appearanceModeKey), 'system');
    await SharedPreferencesUtil.init();
    expect(SharedPreferencesUtil().appearanceMode, 'system');
    expect(AppearanceProvider.parse(SharedPreferencesUtil().appearanceMode), ThemeMode.system);
  });

  for (final handedOut in ['dark', 'light']) {
    test('a $handedOut handed out by an earlier default moves to System once', () async {
      final prefs = await _boot({
        SharedPreferencesUtil.appearanceModeKey: handedOut,
        SharedPreferencesUtil.appearanceDefaultMigrationKey: handedOut,
      });
      expect(prefs.getString(SharedPreferencesUtil.appearanceModeKey), 'system');
    });
  }

  for (final chosen in ['dark', 'light']) {
    test('an explicit $chosen picked in Settings is kept', () async {
      final prefs = await _boot({
        SharedPreferencesUtil.appearanceModeKey: chosen,
        SharedPreferencesUtil.appearanceDefaultMigrationKey: 'system',
      });
      expect(prefs.getString(SharedPreferencesUtil.appearanceModeKey), chosen);
      await SharedPreferencesUtil.init();
      expect(prefs.getString(SharedPreferencesUtil.appearanceModeKey), chosen);
    });
  }

  test('a later explicit choice survives a relaunch after the migration ran', () async {
    final prefs = await _boot({});
    await SharedPreferencesUtil().setAppearanceMode('dark');
    await SharedPreferencesUtil.init();
    expect(prefs.getString(SharedPreferencesUtil.appearanceModeKey), 'dark');
  });
}

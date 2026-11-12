import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/settings_groups.dart';
import 'package:omi/ui/omi_theme.dart';
import 'package:omi/ui/omi_tokens.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('the palette starts dark before the appearance provider resolves', () {
    // The app is dark until someone picks Light or System; the first frame must not flash light.
    expect(OmiColors.active, OmiPalette.dark);
  });

  test('appearance preference defaults to System and round trips', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil();
    expect(AppearanceProvider.parse(prefs.appearanceMode), ThemeMode.system);

    await prefs.setAppearanceMode('dark');
    expect(AppearanceProvider.parse(prefs.appearanceMode), ThemeMode.dark);
    expect((await SharedPreferences.getInstance()).getString(SharedPreferencesUtil.appearanceModeKey), 'dark');
    await prefs.setAppearanceMode('unexpected');
    expect(AppearanceProvider.parse(prefs.appearanceMode), ThemeMode.system);
  });

  test('provider notifies on a change and persists its value', () async {
    var stored = 'invalid';
    final provider = AppearanceProvider(read: () => stored, write: (value) async => stored = value);
    addTearDown(provider.dispose);
    var notifications = 0;
    provider.addListener(() => notifications++);
    expect(provider.mode, ThemeMode.system);
    await provider.setMode(ThemeMode.light);
    expect(provider.mode, ThemeMode.light);
    expect(stored, 'light');
    expect(notifications, 1);
    await provider.setMode(ThemeMode.light);
    expect(notifications, 1);
  });

  test('selecting the displayed default persists it without notifying', () async {
    var stored = 'invalid';
    var writes = 0;
    final provider = AppearanceProvider(
      read: () => stored,
      write: (value) async {
        stored = value;
        writes++;
      },
    );
    addTearDown(provider.dispose);
    var notifications = 0;
    provider.addListener(() => notifications++);

    await provider.setMode(ThemeMode.system);

    expect(stored, 'system');
    expect(writes, 1);
    expect(notifications, 0);
  });

  test('both themes use the corresponding palette', () {
    final light = buildOmiTheme(brightness: Brightness.light);
    final dark = buildOmiTheme(brightness: Brightness.dark);
    expect(light.brightness, Brightness.light);
    expect(light.scaffoldBackgroundColor, const Color(0xFFF3F4F1));
    expect(light.colorScheme.primary, const Color(0xFF3F6212));
    expect(light.colorScheme.onPrimary, Colors.white);
    expect(light.appBarTheme.systemOverlayStyle, SystemUiOverlayStyle.dark);
    expect(dark.brightness, Brightness.dark);
    expect(dark.scaffoldBackgroundColor, const Color(0xFF0A0C0F));
    expect(dark.colorScheme.primary, const Color(0xFFB6F23A));
    expect(dark.appBarTheme.systemOverlayStyle, SystemUiOverlayStyle.light);
  });

  test('System follows either OS brightness', () {
    expect(resolveAppearanceBrightness(ThemeMode.system, Brightness.light), Brightness.light);
    expect(resolveAppearanceBrightness(ThemeMode.system, Brightness.dark), Brightness.dark);
    expect(resolveAppearanceBrightness(ThemeMode.light, Brightness.dark), Brightness.light);
    expect(resolveAppearanceBrightness(ThemeMode.dark, Brightness.light), Brightness.dark);
  });

  testWidgets('Settings picker updates the theme and visible value without a restart', (tester) async {
    final provider = AppearanceProvider(read: () => 'dark', write: (_) async {});
    addTearDown(provider.dispose);
    await tester.pumpWidget(ChangeNotifierProvider<AppearanceProvider>.value(
      value: provider,
      child: Consumer<AppearanceProvider>(builder: (context, appearance, _) {
        final brightness = resolveAppearanceBrightness(appearance.mode, Brightness.dark);
        OmiColors.active = OmiColors.forBrightness(brightness);
        return MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          theme: buildOmiTheme(brightness: Brightness.light),
          darkTheme: buildOmiTheme(brightness: Brightness.dark),
          themeMode: appearance.mode,
          home: const NotificationsDisplayGroupPage(),
        );
      }),
    ));
    expect(Theme.of(tester.element(find.byType(NotificationsDisplayGroupPage))).brightness, Brightness.dark);
    await tester.tap(find.byKey(const ValueKey('settings_row_appearance')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Light').last);
    await tester.pumpAndSettle();
    expect(provider.mode, ThemeMode.light);
    expect(Theme.of(tester.element(find.byType(NotificationsDisplayGroupPage))).brightness, Brightness.light);
    expect(find.text('Light'), findsOneWidget);
    OmiColors.active = OmiPalette.dark;
  });

  testWidgets('appearance rebuild keeps the current route', (tester) async {
    final provider = AppearanceProvider(read: () => 'dark', write: (_) async {});
    final navigatorKey = GlobalKey<NavigatorState>();
    addTearDown(provider.dispose);
    await tester.pumpWidget(ChangeNotifierProvider<AppearanceProvider>.value(
      value: provider,
      child: Consumer<AppearanceProvider>(builder: (context, appearance, _) {
        final brightness = resolveAppearanceBrightness(appearance.mode, Brightness.dark);
        OmiColors.active = OmiColors.forBrightness(brightness);
        return MaterialApp(
          navigatorKey: navigatorKey,
          theme: buildOmiTheme(brightness: Brightness.light),
          darkTheme: buildOmiTheme(brightness: Brightness.dark),
          themeMode: appearance.mode,
          builder: (context, child) => KeyedSubtree(key: ValueKey(brightness), child: child!),
          home: Scaffold(
              body: TextButton(
            onPressed: () => navigatorKey.currentState!.push(MaterialPageRoute<void>(
              builder: (_) => Scaffold(
                  body: Container(
                key: const Key('palette_probe'),
                color: OmiColors.surface1,
                child: const Text('Current conversation'),
              )),
            )),
            child: const Text('Open'),
          )),
        );
      }),
    ));
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    expect(find.text('Current conversation'), findsOneWidget);
    expect(tester.widget<Container>(find.byKey(const Key('palette_probe'))).color, OmiPalette.dark.surface1);
    await provider.setMode(ThemeMode.light);
    await tester.pumpAndSettle();
    expect(find.text('Current conversation'), findsOneWidget);
    expect(tester.widget<Container>(find.byKey(const Key('palette_probe'))).color, OmiPalette.light.surface1);
    OmiColors.active = OmiPalette.dark;
  });

  test('dark palette holds the TTM ink-and-signal values', () {
    const dark = OmiPalette.dark;
    expect([
      dark.surface0,
      dark.surface1,
      dark.surface2,
      dark.surface3,
      dark.border,
      dark.textPrimary,
      dark.textSecondary,
      dark.textTertiary,
      dark.textDisabled,
      dark.accent,
      dark.onAccent,
      dark.success,
      dark.successSurface,
      dark.warning,
      dark.danger,
      dark.dangerSurface,
    ], const [
      Color(0xFF0A0C0F),
      Color(0xFF11151A),
      Color(0xFF171D24),
      Color(0xFF1F2730),
      Color(0xFF27303A),
      Color(0xFFE6EDF3),
      Color(0xFFA3AEBB),
      Color(0xFF7D8896),
      Color(0xFF4B5563),
      Color(0xFFB6F23A),
      Color(0xFF0A0C0F),
      Color(0xFF34D399),
      Color(0x2634D399),
      Color(0xFFFFB454),
      Color(0xFFFF6B6B),
      Color(0x26FF6B6B),
    ]);
  });

  test('light controls contrast their parent surfaces while dark fills stay unchanged', () {
    expect(OmiPalette.dark.chipSurface, const Color(0xFF171D24));
    expect(OmiPalette.dark.messageSurface, const Color(0xFF171D24));
    expect(OmiPalette.dark.categorySurface, const Color(0xFF1C232B));
    expect(OmiPalette.dark.conversationCard, const Color(0xFF11151A));
    expect(OmiPalette.dark.sourceBadgeSurface, const Color(0xFF171D24));
    expect(OmiPalette.light.chipSurface, isNot(OmiPalette.light.surface0));
    expect(OmiPalette.light.messageSurface, isNot(OmiPalette.light.surface1));
    expect(OmiPalette.light.categorySurface, isNot(OmiPalette.light.surface1));
    expect(OmiPalette.light.sourceBadgeSurface, isNot(OmiPalette.light.conversationCard));

    final conversation = ServerConversation(
      id: 'local',
      createdAt: DateTime(2026, 9, 27),
      structured: Structured('Planning', '', emoji: '*'),
    );
    OmiColors.active = OmiPalette.light;
    expect(conversation.getTagColor(), OmiPalette.light.categorySurface);
    expect(conversation.getTagTextColor(), OmiPalette.light.textPrimary);
    OmiColors.active = OmiPalette.dark;
    expect(conversation.getTagColor(), OmiPalette.dark.categorySurface);
    expect(conversation.getTagTextColor(), OmiPalette.dark.textPrimary);
  });
}

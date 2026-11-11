import 'package:flutter/cupertino.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';

import 'package:omi/ui/omi_tokens.dart';

/// Builds the light and dark Material 2 themes from the same semantic palette.
ThemeData buildOmiTheme({Brightness brightness = Brightness.dark}) {
  final palette = OmiColors.forBrightness(brightness);
  final dark = brightness == Brightness.dark;
  final scheme = ColorScheme(
    brightness: brightness,
    primary: palette.accent,
    onPrimary: palette.onAccent,
    secondary: dark ? const Color(0xFF35343B) : palette.surface3,
    onSecondary: palette.textPrimary,
    error: palette.danger,
    onError: palette.onAccent,
    surface: palette.surface0,
    onSurface: palette.textPrimary,
  );
  final overlay = dark ? SystemUiOverlayStyle.light : SystemUiOverlayStyle.dark;

  return ThemeData(
    useMaterial3: false,
    brightness: brightness,
    colorScheme: scheme,
    scaffoldBackgroundColor: palette.surface0,
    appBarTheme: AppBarThemeData(
      backgroundColor: palette.surface0,
      foregroundColor: palette.textPrimary,
      elevation: 0,
      scrolledUnderElevation: 0,
      centerTitle: true,
      titleTextStyle: TextStyle(fontFamily: OmiType.sans, fontSize: 17, fontWeight: FontWeight.w600, color: palette.textPrimary),
      iconTheme: IconThemeData(color: palette.textPrimary),
      actionsIconTheme: IconThemeData(color: palette.textPrimary),
      systemOverlayStyle: overlay,
    ),
    progressIndicatorTheme: ProgressIndicatorThemeData(
      color: palette.accent,
      refreshBackgroundColor: palette.surface2,
      linearTrackColor: palette.surface3,
      circularTrackColor: Colors.transparent,
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      backgroundColor: palette.surface2,
      contentTextStyle: TextStyle(fontSize: 16, fontWeight: FontWeight.w500, color: palette.textPrimary),
      actionTextColor: palette.accent,
      closeIconColor: palette.textSecondary,
      shape: const RoundedRectangleBorder(borderRadius: OmiRadius.mdAll),
      elevation: 0,
    ),
    dialogTheme: DialogThemeData(
      backgroundColor: palette.surface1,
      shape: const RoundedRectangleBorder(borderRadius: OmiRadius.lgAll),
      elevation: dark ? null : 0,
      shadowColor: dark ? null : Colors.transparent,
      surfaceTintColor: dark ? null : Colors.transparent,
    ),
    bottomSheetTheme: BottomSheetThemeData(
      backgroundColor: palette.surface1,
      modalBackgroundColor: palette.surface1,
      shape: const RoundedRectangleBorder(borderRadius: OmiRadius.sheetTop),
      dragHandleColor: palette.border,
      dragHandleSize: const Size(36, 4),
    ),
    filledButtonTheme: FilledButtonThemeData(style: _buttonStyle(palette, filled: true)),
    elevatedButtonTheme: ElevatedButtonThemeData(style: _buttonStyle(palette, filled: true)),
    outlinedButtonTheme: OutlinedButtonThemeData(style: _buttonStyle(palette, filled: false, outlined: true)),
    textButtonTheme: TextButtonThemeData(style: _buttonStyle(palette, filled: false)),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: palette.surface1,
      border: OutlineInputBorder(borderRadius: OmiRadius.mdAll, borderSide: BorderSide(color: palette.border)),
      enabledBorder: OutlineInputBorder(borderRadius: OmiRadius.mdAll, borderSide: BorderSide(color: palette.border)),
      focusedBorder: OutlineInputBorder(borderRadius: OmiRadius.mdAll, borderSide: BorderSide(color: palette.accent, width: 1.5)),
    ),
    dividerTheme: DividerThemeData(color: palette.border, thickness: 1, space: 1),
    chipTheme: ChipThemeData(
      backgroundColor: palette.chipSurface,
      side: BorderSide(color: palette.border),
      shape: const RoundedRectangleBorder(borderRadius: OmiRadius.smAll),
      labelStyle: TextStyle(fontFamily: OmiType.sans, fontSize: 13, color: palette.textPrimary),
    ),
    switchTheme: SwitchThemeData(
      thumbColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) return palette.textDisabled;
        if (states.contains(WidgetState.selected)) return palette.accent;
        return palette.textSecondary;
      }),
      trackColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) return palette.surface2;
        if (states.contains(WidgetState.selected)) return palette.accent.withValues(alpha: 0.5);
        return palette.surface3;
      }),
    ),
    textTheme: TextTheme(
      titleLarge: TextStyle(fontFamily: OmiType.sans, fontSize: 18, color: palette.textPrimary),
      titleMedium: TextStyle(fontFamily: OmiType.sans, fontSize: 16, color: palette.textPrimary),
      bodyMedium: TextStyle(fontFamily: OmiType.sans, fontSize: 14, color: palette.textPrimary),
      labelMedium: TextStyle(fontFamily: OmiType.sans, fontSize: 12, color: palette.textSecondary),
    ),
    textSelectionTheme: TextSelectionThemeData(
      cursorColor: palette.accent,
      selectionColor: palette.accent.withValues(alpha: 0.24),
      selectionHandleColor: palette.accent,
    ),
    cupertinoOverrideTheme: CupertinoThemeData(
      brightness: brightness,
      primaryColor: palette.accent,
    ),
  );
}

/// Buttons are crisp rectangles with the token radius, no shadow: ink on a lime fill for the primary action, a hairline for the rest.
ButtonStyle _buttonStyle(OmiPalette palette, {required bool filled, bool outlined = false}) {
  return ButtonStyle(
    elevation: const WidgetStatePropertyAll(0),
    shape: const WidgetStatePropertyAll(RoundedRectangleBorder(borderRadius: OmiRadius.mdAll)),
    minimumSize: const WidgetStatePropertyAll(Size(64, 44)),
    padding: const WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 18, vertical: 12)),
    textStyle: WidgetStatePropertyAll(TextStyle(fontFamily: OmiType.sans, fontSize: 15, fontWeight: FontWeight.w600)),
    backgroundColor: WidgetStateProperty.resolveWith((states) {
      if (!filled) return Colors.transparent;
      return states.contains(WidgetState.disabled) ? palette.surface3 : palette.accent;
    }),
    foregroundColor: WidgetStateProperty.resolveWith((states) {
      if (states.contains(WidgetState.disabled)) return palette.textDisabled;
      return filled ? palette.onAccent : palette.textPrimary;
    }),
    side: outlined ? WidgetStatePropertyAll(BorderSide(color: palette.border)) : null,
  );
}

/// Keeps implicit intl formatters aligned with the resolved app locale.
void syncIntlDefaultLocale(Locale locale) {
  final tag = Intl.canonicalizedLocale(locale.toLanguageTag());
  if (Intl.defaultLocale == tag) return;
  if (DateFormat.localeExists(tag)) {
    Intl.defaultLocale = tag;
  } else if (DateFormat.localeExists(locale.languageCode)) {
    Intl.defaultLocale = locale.languageCode;
  }
}

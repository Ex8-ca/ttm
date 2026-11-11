/// Design preview: renders real TTM widgets with the bundled fonts and the ink-and-signal theme, and saves PNGs so a
/// design can be reviewed without a phone. It writes nothing unless TTM_PREVIEW_DIR is set:
///
///   TTM_PREVIEW_DIR=/tmp/ttm-preview flutter test test/design/ttm_preview_test.dart
library;

import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/pages/chat/widgets/ai_message.dart';
import 'package:omi/pages/chat/widgets/user_message.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/widgets/home_bottom_bar.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';

final _outDir = Platform.environment['TTM_PREVIEW_DIR'];

Future<void> _loadFonts() async {
  Future<void> load(String family, List<String> files) async {
    final loader = FontLoader(family);
    for (final f in files) {
      loader.addFont(Future.value(ByteData.sublistView(File('assets/fonts/$f').readAsBytesSync())));
    }
    await loader.load();
  }

  await load('Space Grotesk',
      ['SpaceGrotesk-Regular.ttf', 'SpaceGrotesk-Medium.ttf', 'SpaceGrotesk-SemiBold.ttf', 'SpaceGrotesk-Bold.ttf']);
  await load('JetBrains Mono', ['JetBrainsMono-Regular.ttf', 'JetBrainsMono-Medium.ttf', 'JetBrainsMono-Bold.ttf']);
}

Future<void> _shot(WidgetTester tester, String name) async {
  final dir = _outDir;
  if (dir == null) return;
  await tester.pumpAndSettle();
  final boundary = tester.renderObject<RenderRepaintBoundary>(find.byKey(const Key('shot')));
  await tester.runAsync(() async {
    final image = await boundary.toImage(pixelRatio: 2);
    final bytes = (await image.toByteData(format: ui.ImageByteFormat.png))!;
    Directory(dir).createSync(recursive: true);
    File('$dir/$name.png').writeAsBytesSync(bytes.buffer.asUint8List());
  });
}

Widget _frame(Widget child, {Brightness brightness = Brightness.dark, ConversationProvider? provider}) {
  OmiColors.active = OmiColors.forBrightness(brightness);
  return MultiProvider(
    providers: [
      if (provider != null) ChangeNotifierProvider<ConversationProvider>.value(value: provider),
      ChangeNotifierProvider<ConnectivityProvider>(create: (_) => ConnectivityProvider()),
    ],
    child: MaterialApp(
      debugShowCheckedModeBanner: false,
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      theme: buildOmiTheme(brightness: brightness),
      home: Scaffold(
        body: RepaintBoundary(
          key: const Key('shot'),
          child: Container(color: OmiColors.surface0, child: child),
        ),
      ),
    ),
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late ConversationProvider provider;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    await _loadFonts();
    provider = ConversationProvider(
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
      isSignedIn: () => true,
    );
  });
  tearDown(() {
    OmiColors.active = OmiPalette.dark;
    provider.dispose();
  });

  ServerConversation conv(String id, int h, int m, String title, String overview, {int minutes = 4, bool starred = false}) {
    final start = DateTime(2026, 11, 11, h, m);
    return ServerConversation(
      id: id,
      createdAt: start,
      startedAt: start,
      finishedAt: start.add(Duration(minutes: minutes)),
      structured: Structured(title, overview, emoji: ''),
      status: ConversationStatus.completed,
      starred: starred,
    );
  }

  final rows = [
    conv('a', 10, 45, "Rob's vehicle repair", 'A repair on Rob\'s vehicle involving a new wheel.', minutes: 4),
    conv('b', 10, 9, "Steak pickup for tonight's dinner", 'Picking up steaks on the way home.', minutes: 2, starred: true),
    conv('c', 10, 5, 'Scheduling January dates', 'Dates you plan to cancel; revisit later.', minutes: 6),
    conv('d', 9, 58, 'Standby generator: cost and fuel', 'Cost and fuel type discussion.', minutes: 11),
  ];

  for (final brightness in [Brightness.dark, Brightness.light]) {
    testWidgets('conversation rows (${brightness.name})', (tester) async {
      OmiColors.active = OmiColors.forBrightness(brightness);
      provider.conversations = rows;
      tester.view.physicalSize = const Size(780, 1100);
      tester.view.devicePixelRatio = 2;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(_frame(
        provider: provider,
        brightness: brightness,
        Padding(
          padding: const EdgeInsets.only(top: 48),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
              child: Row(children: [
                Text('Home', style: OmiType.title1),
                const SizedBox(width: 16),
                Text('Tasks', style: OmiType.title1.copyWith(color: OmiColors.textTertiary)),
              ]),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 4),
              child: Text('TODAY · NOV 11', style: OmiType.label),
            ),
            for (var i = 0; i < rows.length; i++)
              ConversationListItem(conversation: rows[i], date: DateTime(2026, 11, 11), conversationIdx: i),
          ]),
        ),
      ));
      await _shot(tester, 'rows_${brightness.name}');
    });
  }

  for (final brightness in [Brightness.dark, Brightness.light]) {
    testWidgets('components (${brightness.name})', (tester) async {
      OmiColors.active = OmiColors.forBrightness(brightness);
      tester.view.physicalSize = const Size(780, 1500);
      tester.view.devicePixelRatio = 2;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(_frame(
        brightness: brightness,
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 56, 16, 16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Components', style: OmiType.title2),
            const SizedBox(height: 4),
            Text('TYPE', style: OmiType.label),
            Text('Large title 34', style: OmiType.largeTitle),
            Text('Headline 17 semibold', style: OmiType.headline),
            Text('Body 17 regular: the quick brown fox', style: OmiType.body),
            Text('Footnote 13 secondary', style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
            Text('10:45  4m 12s  2 SPEAKERS', style: OmiType.monoAccent),
            const SizedBox(height: 16),
            Text('BUTTONS', style: OmiType.label),
            const SizedBox(height: 8),
            Wrap(spacing: 10, runSpacing: 10, children: [
              FilledButton(onPressed: () {}, child: const Text('Primary')),
              OutlinedButton(onPressed: () {}, child: const Text('Outlined')),
              TextButton(onPressed: () {}, child: const Text('Text')),
              ElevatedButton(onPressed: () {}, child: const Text('Elevated')),
            ]),
            const SizedBox(height: 16),
            Text('CONTROLS', style: OmiType.label),
            Row(children: [
              Switch(value: true, onChanged: (_) {}),
              Switch(value: false, onChanged: (_) {}),
              const SizedBox(width: 12),
              const SizedBox(width: 120, child: LinearProgressIndicator(value: 0.6)),
            ]),
            const SizedBox(height: 12),
            Text('SURFACES', style: OmiType.label),
            const SizedBox(height: 8),
            for (final c in [OmiColors.surface1, OmiColors.surface2, OmiColors.surface3])
              Container(
                height: 36,
                margin: const EdgeInsets.only(bottom: 6),
                decoration: BoxDecoration(color: c, borderRadius: OmiRadius.mdAll, border: Border.all(color: OmiColors.border)),
                alignment: Alignment.centerLeft,
                padding: const EdgeInsets.symmetric(horizontal: 12),
                child: Text('Surface', style: OmiType.footnote),
              ),
            Row(children: [
              for (final c in [OmiColors.success, OmiColors.warning, OmiColors.danger, OmiColors.accent])
                Container(width: 40, height: 24, margin: const EdgeInsets.only(right: 8), color: c),
            ]),
          ]),
        ),
      ));
      await _shot(tester, 'components_${brightness.name}');
    });
  }

  for (final brightness in [Brightness.dark, Brightness.light]) {
    testWidgets('chat and ask bar (${brightness.name})', (tester) async {
      OmiColors.active = OmiColors.forBrightness(brightness);
      tester.view.physicalSize = const Size(780, 1300);
      tester.view.devicePixelRatio = 2;
      addTearDown(tester.view.reset);
      ServerMessage msg(String text, MessageSender who) =>
          ServerMessage('m${text.hashCode}', DateTime(2026, 11, 11, 10, 50), text, who, MessageType.text, null, false, [], [], []);
      await tester.pumpWidget(_frame(
        brightness: brightness,
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 56, 16, 16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Ask', style: OmiType.title2),
            const SizedBox(height: 14),
            HumanMessage(message: msg('What did we decide about the generator?', MessageSender.human)),
            const SizedBox(height: 14),
            AIMessage(
              message: msg('No decision yet. The talk was brief and unresolved, with a note that it was probably not needed.', MessageSender.ai),
              sendMessage: (_) {},
              displayOptions: false,
              updateConversation: (_) {},
              setMessageNps: (_, {reason}) {},
            ),
            const SizedBox(height: 14),
            HumanMessage(message: msg('Who is picking up the steaks?', MessageSender.human)),
            const SizedBox(height: 14),
            AIMessage(
              message: msg('You are. You said you would grab them on the way home.', MessageSender.ai),
              sendMessage: (_) {},
              displayOptions: false,
              updateConversation: (_) {},
              setMessageNps: (_, {reason}) {},
            ),
            const Spacer(),
            const HomeAskAnythingButton(),
            const SizedBox(height: 24),
          ]),
        ),
      ));
      await _shot(tester, 'chat_${brightness.name}');
    });
  }
}

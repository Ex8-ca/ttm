import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/task_integrations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/action_items/widgets/task_selection_action_bar.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/ui/ui.dart';

ActionItemWithMetadata task(int i) => ActionItemWithMetadata(id: 't$i', description: 'Task $i', completed: false);

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  Future<ActionItemsProvider> pump(WidgetTester tester, {required int count, List<List<String>>? deletes, int pageSize = 1000}) async {
    final all = [for (var i = 0; i < count; i++) task(i)];
    final tasks = ActionItemsProvider(
      getActionItems: ({
        int limit = 50,
        int offset = 0,
        bool? completed,
        String? conversationId,
        DateTime? startDate,
        DateTime? endDate,
        DateTime? dueStartDate,
        DateTime? dueEndDate,
      }) async {
        final page = all.skip(offset).take(pageSize).toList();
        return ActionItemsResponse(actionItems: page, hasMore: offset + page.length < all.length);
      },
      bulkDeleteActionItemsRequest: (ids) async {
        deletes?.add(List<String>.of(ids));
        return ids;
      },
    );
    final connections = TaskIntegrationProvider(
      supportsAppleReminders: false,
      readApplePermission: () async => false,
      fetchStatus: () async => TaskIntegrationsResponse(defaultApp: null, integrations: const {}),
    );
    addTearDown(tasks.dispose);
    addTearDown(connections.dispose);
    await tasks.ensureLoaded();
    tasks.startSelection();
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks),
        ChangeNotifierProvider<TaskIntegrationProvider>.value(value: connections),
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        theme: buildOmiTheme(brightness: Brightness.dark),
        home: const Scaffold(body: Align(alignment: Alignment.bottomCenter, child: TaskSelectionActionBar())),
      ),
    ));
    await tester.pumpAndSettle();
    return tasks;
  }

  testWidgets('select all, un-select a few, delete the rest', (tester) async {
    final deletes = <List<String>>[];
    final tasks = await pump(tester, count: 5, deletes: deletes);
    expect(find.text('0 selected'), findsOneWidget);

    await tester.tap(find.byKey(const Key('task_selection_toggle_all')));
    await tester.pumpAndSettle();
    expect(tasks.selectedCount, 5);
    expect(find.text('5 selected'), findsOneWidget);
    expect(find.text('Deselect All'), findsOneWidget);

    tasks.toggleItemSelection('t1'); // the page does this when a row is tapped
    tasks.toggleItemSelection('t3');
    await tester.pumpAndSettle();
    expect(find.text('3 selected'), findsOneWidget);
    expect(find.text('Select All'), findsOneWidget);

    await tester.tap(find.byTooltip('Delete selected'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete').last);
    await tester.pumpAndSettle();

    expect(deletes.single.toSet(), {'t0', 't2', 't4'});
    expect(tasks.actionItems.map((t) => t.id).toSet(), {'t1', 't3'});
  });

  testWidgets('Deselect All clears the selection', (tester) async {
    final tasks = await pump(tester, count: 3);
    await tester.tap(find.byKey(const Key('task_selection_toggle_all')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('task_selection_toggle_all')));
    await tester.pumpAndSettle();
    expect(tasks.selectedCount, 0);
    expect(find.text('0 selected'), findsOneWidget);
  });

  testWidgets('Select All covers tasks beyond the first loaded page', (tester) async {
    final tasks = await pump(tester, count: 7, pageSize: 3);
    expect(tasks.actionItems.length, 3);
    await tester.tap(find.byKey(const Key('task_selection_toggle_all')));
    await tester.pumpAndSettle();
    expect(tasks.actionItems.length, 7);
    expect(tasks.selectedCount, 7);
  });
}

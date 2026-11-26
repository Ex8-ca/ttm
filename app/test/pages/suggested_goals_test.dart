import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/goals.dart';
import 'package:omi/pages/goals/suggested_goals.dart';
import 'package:omi/providers/goals_provider.dart';

GoalCandidate cand(String id, String title) =>
    GoalCandidate(id: id, title: title, goalType: 'numeric', target: 3, reasoning: 'You said you need to walk more.');

Future<void> pump(WidgetTester tester, SuggestedGoals widget, {GoalsProvider? goals}) async {
  await tester.pumpWidget(MaterialApp(
    home: ChangeNotifierProvider<GoalsProvider>.value(
      value: goals ?? GoalsProvider(goalsFetcher: () async => <Goal>[]),
      child: Scaffold(body: SingleChildScrollView(child: widget)),
    ),
  ));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('shows nothing when there is nothing suggested', (tester) async {
    await pump(tester, SuggestedGoals(loader: () async => const []));
    expect(find.text('Suggested from your conversations'), findsNothing);
  });

  testWidgets('Add goal accepts the candidate and removes it; Dismiss hides it', (tester) async {
    final accepted = <String>[], dismissed = <String>[];
    await pump(
      tester,
      SuggestedGoals(
        loader: () async => [cand('a', 'Walk three times a week'), cand('b', 'Call mom every Sunday')],
        accept: (id) async {
          accepted.add(id);
          return true;
        },
        dismiss: (id) async {
          dismissed.add(id);
          return true;
        },
      ),
    );
    expect(find.text('Walk three times a week'), findsOneWidget);
    expect(find.text('You said you need to walk more.'), findsNWidgets(2));

    await tester.tap(find.byKey(const ValueKey('goal_candidate_add_a')));
    await tester.pumpAndSettle();
    expect(accepted, ['a']);
    expect(find.text('Walk three times a week'), findsNothing);

    await tester.tap(find.byKey(const ValueKey('goal_candidate_dismiss_b')));
    await tester.pumpAndSettle();
    expect(dismissed, ['b']);
    expect(find.text('Suggested from your conversations'), findsNothing);
  });

  testWidgets('a failed accept keeps the suggestion on screen', (tester) async {
    await pump(tester, SuggestedGoals(loader: () async => [cand('a', 'Walk three times a week')], accept: (_) async => false));
    await tester.tap(find.byKey(const ValueKey('goal_candidate_add_a')));
    await tester.pumpAndSettle();
    expect(find.text('Walk three times a week'), findsOneWidget);
  });
}

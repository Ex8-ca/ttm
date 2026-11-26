import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/goals.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/ui/ui.dart';

/// Goals TTM heard you wish for in your conversations ("I need to walk more"). Each is an offer: Add makes it a real goal, Dismiss
/// hides it for good. Nothing is added on its own.
class SuggestedGoals extends StatefulWidget {
  const SuggestedGoals(
      {super.key, @visibleForTesting this.loader, @visibleForTesting this.accept, @visibleForTesting this.dismiss});

  final Future<List<GoalCandidate>> Function()? loader;
  final Future<bool> Function(String id)? accept;
  final Future<bool> Function(String id)? dismiss;

  @override
  State<SuggestedGoals> createState() => SuggestedGoalsState();
}

class SuggestedGoalsState extends State<SuggestedGoals> {
  List<GoalCandidate> _items = const [];

  @override
  void initState() {
    super.initState();
    refresh();
  }

  Future<void> refresh() async {
    final items = await (widget.loader ?? getGoalCandidates)();
    if (mounted) setState(() => _items = items);
  }

  Future<void> _act(GoalCandidate c, {required bool add}) async {
    final ok = await (add ? (widget.accept ?? acceptGoalCandidate) : (widget.dismiss ?? dismissGoalCandidate))(c.id);
    if (!mounted) return;
    if (ok) {
      setState(() => _items = _items.where((x) => x.id != c.id).toList());
      if (add) await context.read<GoalsProvider>().refresh();
    }
  }

  String _detail(GoalCandidate c) {
    switch (c.goalType) {
      case 'boolean':
        return 'Done / not done';
      case 'numeric':
        return 'Target ${c.target % 1 == 0 ? c.target.toInt() : c.target}';
      default:
        return 'Scale, target ${c.target % 1 == 0 ? c.target.toInt() : c.target}';
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_items.isEmpty) return const SizedBox.shrink();
    final t = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, OmiSpacing.md, OmiSpacing.lg, OmiSpacing.md),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Suggested from your conversations', style: t.titleSmall),
        const SizedBox(height: 4),
        Text('Goals you seemed to want. Add the ones you mean.', style: t.bodySmall),
        const SizedBox(height: 8),
        for (final c in _items)
          Card(
            key: ValueKey('goal_candidate_${c.id}'),
            margin: const EdgeInsets.only(bottom: 8),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(c.title, style: t.titleMedium),
                const SizedBox(height: 2),
                Text(_detail(c), style: t.bodySmall),
                if (c.reasoning.isNotEmpty) ...[
                  const SizedBox(height: 6),
                  Text(c.reasoning, style: t.bodyMedium),
                ],
                const SizedBox(height: 8),
                Row(children: [
                  FilledButton(
                      key: ValueKey('goal_candidate_add_${c.id}'),
                      onPressed: () => _act(c, add: true),
                      child: const Text('Add goal')),
                  const SizedBox(width: 8),
                  TextButton(
                      key: ValueKey('goal_candidate_dismiss_${c.id}'),
                      onPressed: () => _act(c, add: false),
                      child: const Text('Dismiss')),
                ]),
              ]),
            ),
          ),
      ]),
    );
  }
}

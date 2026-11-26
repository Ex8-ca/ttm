import 'package:flutter/material.dart';

import 'package:omi/services/calendar_sync.dart';

/// "Calendar": lets the phone's calendar (read-only) tell YOUR server which appointments exist, so each conversation is tied to the
/// appointment it happened during and the summary knows the occasion. Events are sent only to the server set above.
class CalendarCard extends StatefulWidget {
  const CalendarCard({super.key});

  @override
  State<CalendarCard> createState() => _CalendarCardState();
}

class _CalendarCardState extends State<CalendarCard> {
  final _sync = CalendarSync.instance;
  bool _busy = false;
  String? _msg;
  String? _err;

  @override
  void initState() {
    super.initState();
    _sync.changes.addListener(_refresh);
  }

  @override
  void dispose() {
    _sync.changes.removeListener(_refresh);
    super.dispose();
  }

  void _refresh() {
    if (mounted) setState(() {});
  }

  Future<void> _toggle(bool on) async {
    setState(() {
      _busy = true;
      _msg = null;
      _err = null;
    });
    if (on) {
      final ok = await _sync.enable();
      if (!ok) _err = 'Calendar access was not granted. You can allow it in the phone\'s app settings.';
    } else {
      await _sync.disable();
    }
    if (mounted) setState(() => _busy = false);
  }

  Future<void> _syncNow() async {
    setState(() {
      _busy = true;
      _msg = null;
      _err = null;
    });
    final n = await _sync.sync(force: true);
    if (!mounted) return;
    setState(() {
      _busy = false;
      if (n == null) {
        _err = 'Could not sync. Check the server address above and the calendar permission.';
      } else {
        _msg = 'Sent $n event${n == 1 ? '' : 's'} to your server.';
      }
    });
  }

  String _ago(DateTime t) {
    final d = DateTime.now().difference(t);
    if (d.inMinutes < 1) return 'just now';
    if (d.inHours < 1) return '${d.inMinutes} min ago';
    if (d.inDays < 1) return '${d.inHours} h ago';
    return '${d.inDays} d ago';
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final last = _sync.lastSync;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text('Calendar', style: t.titleMedium),
      const SizedBox(height: 6),
      Text(
        'Lets a conversation be tied to the appointment it happened during (for example the 1 pm visit with your doctor), so its summary and '
        'memories know the occasion. Reads your phone\'s calendar (read-only) and sends the events only to your server above.',
        style: t.bodySmall,
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Use my phone\'s calendar'),
        subtitle: Text(_sync.enabled && last != null ? 'Last synced ${_ago(last)} (${_sync.lastCount} events)' : 'Off'),
        value: _sync.enabled,
        onChanged: _busy ? null : _toggle,
      ),
      if (_err != null) Text(_err!, style: t.bodyMedium?.copyWith(color: Theme.of(context).colorScheme.error)),
      if (_msg != null) Text(_msg!, style: t.bodyMedium),
      if (_sync.enabled) ...[
        const SizedBox(height: 8),
        Align(
          alignment: Alignment.centerLeft,
          child: OutlinedButton(onPressed: _busy ? null : _syncNow, child: Text(_busy ? 'Working…' : 'Sync now')),
        ),
      ],
    ]);
  }
}

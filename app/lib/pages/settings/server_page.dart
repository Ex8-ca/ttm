import 'dart:async';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/preferences.dart';
import 'package:omi/brand.dart';
import 'package:omi/env/backend_url_override.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/calendar_card.dart';
import 'package:omi/pages/settings/ask_destination_card.dart';
import 'package:omi/pages/settings/summary_model_card.dart';

/// Where this phone sends audio and talks to: the user's own TTM server (Docker on a LAN, tailnet or domain).
class ServerPage extends StatefulWidget {
  const ServerPage({super.key});

  @override
  State<ServerPage> createState() => _ServerPageState();
}

class _ServerPageState extends State<ServerPage> {
  late final TextEditingController _controller;
  String? _error;
  String? _status;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    final saved = SharedPreferencesUtil().customBackendUrl;
    _controller = TextEditingController(text: saved.isNotEmpty ? saved : (Env.apiBaseUrl ?? ''));
    _controller.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  String? _normalized() {
    try {
      var raw = _controller.text.trim();
      if (raw.isNotEmpty && !raw.contains('://')) raw = 'http://$raw'; // bare "host:port" -> http
      return BackendUrlOverride.parse(raw).url;
    } on FormatException catch (e) {
      _error = e.message;
      return null;
    }
  }

  Future<void> _save() async {
    setState(() {
      _error = null;
      _status = null;
    });
    final url = _normalized();
    if (url == null) {
      setState(() {});
      return;
    }
    SharedPreferencesUtil().customBackendUrl = url;
    BackendUrlOverride.restore(url);
    _controller.text = url;
    setState(() => _status = 'Saved. Restart the app so everything reconnects to the new server.');
  }

  Future<void> _test() async {
    setState(() {
      _error = null;
      _status = null;
      _busy = true;
    });
    final url = _normalized();
    if (url == null) {
      setState(() => _busy = false);
      return;
    }
    try {
      final r = await http.get(Uri.parse('${url}v1/health')).timeout(const Duration(seconds: 6));
      setState(() => _status = r.statusCode < 500
          ? 'Reached the server (HTTP ${r.statusCode}).'
          : 'The server answered with an error (HTTP ${r.statusCode}).');
    } on TimeoutException {
      setState(() => _error = 'No answer in 6 seconds. Is Tailscale on and the server running?');
    } catch (e) {
      setState(() => _error = 'Could not connect: $e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final srv = Brand.describeServer(_controller.text.contains('://') ? _controller.text : 'http://${_controller.text}');
    return Scaffold(
      appBar: AppBar(title: const Text('Server')),
      body: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          Text(
            'Your recordings and transcripts go to a server you run yourself (Docker), on your home network, your tailnet '
            'or your own domain. Nothing is sent to ${Brand.name}.',
            style: t.bodyMedium,
          ),
          const SizedBox(height: 20),
          TextField(
            controller: _controller,
            keyboardType: TextInputType.url,
            autocorrect: false,
            decoration: const InputDecoration(
              labelText: 'Server address',
              hintText: 'https://my-server.tailXXXX.ts.net',
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 8),
          Text('Sending to ${srv.host} (${srv.kind}).', style: t.bodySmall),
          if (_error != null) ...[
            const SizedBox(height: 12),
            Text(_error!, style: t.bodyMedium?.copyWith(color: Theme.of(context).colorScheme.error)),
          ],
          if (_status != null) ...[
            const SizedBox(height: 12),
            Text(_status!, style: t.bodyMedium),
          ],
          const SizedBox(height: 20),
          Wrap(spacing: 12, runSpacing: 8, children: [
            FilledButton(onPressed: _busy ? null : _save, child: const Text('Save')),
            OutlinedButton(onPressed: _busy ? null : _test, child: Text(_busy ? 'Testing…' : 'Test connection')),
          ]),
          const SizedBox(height: 12),
          Text(
            'Plain http:// is accepted only on a private network (tailnet, LAN, localhost). Public addresses must use https://.',
            style: t.bodySmall,
          ),
          const SizedBox(height: 28),
          const Divider(),
          const SizedBox(height: 16),
          const SummaryModelCard(),
          const SizedBox(height: 28),
          const Divider(),
          const SizedBox(height: 16),
          const AskDestinationCard(),
          const SizedBox(height: 28),
          const Divider(),
          const SizedBox(height: 16),
          const CalendarCard(),
          const SizedBox(height: 24),
        ],
      ),
    );
  }
}

import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';

/// "Ask destination": where a spoken question from the pendant is answered. Only the question is sent.
/// Default = the restricted pendant gateway the server operator configured; Hermes / OpenAI-compatible / Anthropic = the assistant you pick, saved on YOUR server
/// (the API key is sent there once and never comes back to the phone).
class AskDestinationCard extends StatefulWidget {
  const AskDestinationCard({super.key, this.apiCall, this.baseUrl});

  /// Seams for tests; production uses the app's authenticated [makeApiCall] and the configured server address.
  final Future<http.Response?> Function({
    required String url,
    required Map<String, String> headers,
    required String body,
    required String method,
    Duration? timeout,
  })? apiCall;
  final String? baseUrl;

  @override
  State<AskDestinationCard> createState() => _AskDestinationCardState();
}

class _AskDestinationCardState extends State<AskDestinationCard> {
  final _url = TextEditingController();
  final _model = TextEditingController();
  final _key = TextEditingController();
  String _provider = 'ttm';
  bool _hasKey = false;
  bool _loaded = false;
  bool _busy = false;
  bool _finding = false;
  String? _msg;
  String? _err;

  String get _base => widget.baseUrl ?? Env.apiBaseUrl ?? '';

  Future<http.Response?> _call({
    required String url,
    required Map<String, String> headers,
    required String body,
    required String method,
    Duration? timeout,
  }) =>
      (widget.apiCall ?? makeApiCall)(url: url, headers: headers, body: body, method: method, timeout: timeout);

  static const _hints = {
    'hermes': 'http://ai5080.taila6e2e.ts.net:6789/v1',
    'openai': 'https://api.openai.com/v1',
    'anthropic': 'https://api.anthropic.com',
  };

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _url.dispose();
    _model.dispose();
    _key.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final r = await _call(url: '${_base}v1/ttm/settings', headers: {}, body: '', method: 'GET');
    if (!mounted) return;
    if (r == null || r.statusCode != 200) {
      setState(() => _err = 'Could not read settings from the server.');
      return;
    }
    final ask = (jsonDecode(r.body) as Map<String, dynamic>)['ask'] as Map<String, dynamic>? ?? {};
    setState(() {
      _provider = (ask['provider'] ?? 'ttm') as String;
      _url.text = (ask['base_url'] ?? '') as String;
      _model.text = (ask['model'] ?? '') as String;
      _hasKey = ask['has_key'] == true;
      _loaded = true;
    });
  }

  Future<void> _save() async {
    setState(() {
      _busy = true;
      _msg = null;
      _err = null;
    });
    final r = await _call(
        url: '${_base}v1/ttm/settings',
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({
          'ask': {
            'provider': _provider,
            'base_url': _url.text.trim(),
            'model': _model.text.trim(),
            if (_key.text.trim().isNotEmpty) 'api_key': _key.text.trim(),
          }
        }),
        method: 'PATCH');
    if (!mounted) return;
    setState(() {
      _busy = false;
      if (r != null && r.statusCode == 200) {
        _msg = 'Saved on your server.';
        if (_key.text.trim().isNotEmpty) _hasKey = true;
        _key.clear();
      } else {
        _err = r == null ? 'No answer from the server.' : 'Save failed (${r.statusCode})';
      }
    });
  }

  /// Ask the endpoint (with the values typed above, saved or not) which models it offers, then let the user pick one.
  Future<void> _findModels() async {
    setState(() {
      _finding = true;
      _msg = null;
      _err = null;
    });
    final r = await _call(
        url: '${_base}v1/ttm/settings/ask-models',
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({
          'provider': _provider,
          'base_url': _url.text.trim(),
          if (_key.text.trim().isNotEmpty) 'api_key': _key.text.trim(),
        }),
        method: 'POST',
        timeout: const Duration(seconds: 30));
    if (!mounted) return;
    List<String> models = [];
    String? error;
    if (r == null) {
      error = 'No answer from the server.';
    } else if (r.statusCode != 200) {
      error = r.statusCode == 403 ? 'Only your paired phone can look up models.' : 'Lookup failed (${r.statusCode}).';
    } else {
      final j = jsonDecode(r.body) as Map<String, dynamic>;
      models = [for (final m in (j['models'] as List? ?? const [])) m.toString()];
      error = j['error'] as String?;
    }
    setState(() {
      _finding = false;
      if (models.isEmpty) _err = error ?? 'The endpoint listed no models.';
    });
    if (models.isEmpty) return;
    if (models.length == 1) {
      setState(() {
        _model.text = models.single;
        _msg = 'Found ${models.single}. Press Save to keep it.';
      });
      return;
    }
    final picked = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => SafeArea(
        child: ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.of(ctx).size.height * 0.7),
          child: ListView(shrinkWrap: true, children: [
            const Padding(padding: EdgeInsets.all(16), child: Text('Pick a model')),
            for (final m in models)
              ListTile(title: Text(m), selected: m == _model.text.trim(), onTap: () => Navigator.pop(ctx, m)),
          ]),
        ),
      ),
    );
    if (picked != null && mounted) {
      setState(() {
        _model.text = picked;
        _msg = 'Selected $picked. Press Save to keep it.';
      });
    }
  }

  Future<void> _test() async {
    setState(() {
      _busy = true;
      _msg = null;
      _err = null;
    });
    final r = await _call(
        url: '${_base}v1/ttm/settings/test-ask',
        headers: {'Content-Type': 'application/json'},
        body: '{}',
        method: 'POST',
        timeout: const Duration(seconds: 120));
    if (!mounted) return;
    setState(() {
      _busy = false;
      if (r == null || r.statusCode != 200) {
        _err = 'No answer from the server.';
        return;
      }
      final j = jsonDecode(r.body) as Map<String, dynamic>;
      if (j['ok'] == true) {
        _msg = 'Replied "${j['reply']}"${j['ms'] != null ? ' in ${j['ms']} ms' : ''}.';
      } else {
        _err = 'Test failed: ${j['error'] ?? 'empty reply'}';
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    if (!_loaded && _err == null) return const Padding(padding: EdgeInsets.all(20), child: LinearProgressIndicator());
    final external = _provider != 'ttm';
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text('Ask destination', style: t.titleMedium),
      const SizedBox(height: 6),
      Text(
        'Where a "Talk to Hermes" question from the pendant is answered. Only the question is sent, never your recordings. '
        'Hermes at your full-tools address can act on what you say, so keep it on your tailnet. '
        'Answers also appear in your TTM chat. Only your paired phone can change this.',
        style: t.bodySmall,
      ),
      const SizedBox(height: 12),
      DropdownButtonFormField<String>(
        initialValue: _provider,
        isExpanded: true,
        decoration: const InputDecoration(labelText: 'Answer with', border: OutlineInputBorder()),
        items: const [
          DropdownMenuItem(value: 'ttm', child: Text('Restricted pendant gateway (default)')),
          DropdownMenuItem(value: 'hermes', child: Text('Hermes')),
          DropdownMenuItem(value: 'openai', child: Text('OpenAI-compatible')),
          DropdownMenuItem(value: 'anthropic', child: Text('Anthropic')),
        ],
        onChanged: (v) => setState(() {
          _provider = v ?? 'ttm';
          if (_url.text.isEmpty && _hints.containsKey(_provider)) _url.text = _hints[_provider]!;
        }),
      ),
      if (external) ...[
        const SizedBox(height: 12),
        TextField(
          controller: _url,
          keyboardType: TextInputType.url,
          autocorrect: false,
          decoration: InputDecoration(
              labelText: 'Endpoint', hintText: _hints[_provider], border: const OutlineInputBorder()),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _model,
          autocorrect: false,
          decoration: InputDecoration(
            labelText: 'Model name',
            helperText: _provider == 'hermes' ? 'Leave blank to use hermes-agent, or find the list.' : 'Type one, or find the list.',
            border: const OutlineInputBorder(),
            suffixIcon: _finding
                ? const Padding(padding: EdgeInsets.all(12), child: SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)))
                : IconButton(tooltip: 'Find models', icon: const Icon(Icons.search), onPressed: _busy ? null : _findModels),
          ),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _key,
          obscureText: true,
          autocorrect: false,
          decoration: InputDecoration(
            labelText: 'API key',
            helperText: _hasKey ? 'A key is saved on your server. Leave blank to keep it.' : null,
            border: const OutlineInputBorder(),
          ),
        ),
      ],
      if (_err != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text(_err!, style: t.bodyMedium?.copyWith(color: Theme.of(context).colorScheme.error))),
      if (_msg != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text(_msg!, style: t.bodyMedium)),
      const SizedBox(height: 12),
      Wrap(spacing: 12, runSpacing: 8, children: [
        FilledButton(onPressed: _busy ? null : _save, child: const Text('Save')),
        OutlinedButton(onPressed: _busy ? null : _test, child: Text(_busy ? 'Working…' : 'Test')),
      ]),
    ]);
  }
}

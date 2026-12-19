import 'dart:convert';

import 'package:flutter/material.dart';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';

/// "Summary model": the language model the TTM server uses to write conversation titles, summaries and the daily recap.
/// Any OpenAI-compatible endpoint (a local model on your tailnet/LAN, OpenAI, Groq, ...) or Anthropic. Stored on YOUR server;
/// the API key is sent there once and never comes back to the phone.
class SummaryModelCard extends StatefulWidget {
  const SummaryModelCard({super.key});

  @override
  State<SummaryModelCard> createState() => _SummaryModelCardState();
}

class _SummaryModelCardState extends State<SummaryModelCard> {
  final _url = TextEditingController();
  final _model = TextEditingController();
  final _key = TextEditingController();
  bool _noThink = false;
  bool _hasKey = false;
  bool _loaded = false;
  bool _busy = false;
  String _provider = 'openai';
  String? _msg;
  String? _err;
  String? _running; // what the server says it is really serving (from the last test)
  String? _runningSource;
  bool? _match;

  String get _base => Env.apiBaseUrl ?? '';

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
    final r = await makeApiCall(url: '${_base}v1/ttm/settings', headers: {}, body: '', method: 'GET');
    if (!mounted) return;
    if (r == null || r.statusCode != 200) {
      setState(() => _err = 'Could not read settings from the server.');
      return;
    }
    final llm = (jsonDecode(r.body) as Map<String, dynamic>)['llm'] as Map<String, dynamic>? ?? {};
    setState(() {
      _url.text = (llm['base_url'] ?? '') as String;
      _model.text = (llm['model'] ?? '') as String;
      _noThink = llm['no_think'] == true;
      _hasKey = llm['has_key'] == true;
      _provider = (llm['provider'] ?? 'openai') as String;
      _loaded = true;
    });
  }

  Future<void> _save() async {
    setState(() {
      _busy = true;
      _msg = null;
      _err = null;
    });
    final body = {
      'llm': {
        'provider': _provider,
        'base_url': _url.text.trim(),
        'model': _model.text.trim(),
        'no_think': _noThink,
        if (_key.text.trim().isNotEmpty) 'api_key': _key.text.trim(),
      }
    };
    final r = await makeApiCall(
        url: '${_base}v1/ttm/settings',
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode(body),
        method: 'PATCH');
    if (!mounted) return;
    setState(() {
      _busy = false;
      if (r != null && r.statusCode == 200) {
        _msg = 'Saved on your server.';
        if (_key.text.trim().isNotEmpty) _hasKey = true;
        _key.clear();
      } else {
        _err = r == null
            ? 'No answer from the server.'
            : (jsonDecode(r.body)['detail'] ?? 'Save failed (${r.statusCode})').toString();
      }
    });
  }

  Future<void> _test() async {
    setState(() {
      _busy = true;
      _msg = null;
      _err = null;
      _running = null;
      _match = null;
    });
    final r = await makeApiCall(
        url: '${_base}v1/ttm/settings/test-llm',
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
      final srv = j['server'] as Map<String, dynamic>?;
      _running = srv?['running'] as String?;
      _runningSource = srv?['source'] as String?;
      _match = srv?['match'] as bool?;
      if (j['ok'] == true) {
        _msg = 'Model replied "${j['reply']}" in ${j['ms']} ms.';
      } else {
        _err = 'Model test failed: ${j['error'] ?? 'empty reply'}';
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    if (!_loaded && _err == null) return const Padding(padding: EdgeInsets.all(20), child: LinearProgressIndicator());
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text('Summary model', style: t.titleMedium),
      const SizedBox(height: 6),
      Text(
        'Writes each conversation\'s title and summary right after you stop talking, and your daily recap. '
        'Use a model on your own network (for example http://my-server.tailXXXX.ts.net:8888/v1) to keep transcripts private.',
        style: t.bodySmall,
      ),
      const SizedBox(height: 12),
      DropdownButtonFormField<String>(
        initialValue: _provider,
        isExpanded: true,
        decoration: const InputDecoration(labelText: 'Type', border: OutlineInputBorder()),
        items: const [
          DropdownMenuItem(value: 'openai', child: Text('OpenAI-compatible (local, OpenAI, Groq, ...)', overflow: TextOverflow.ellipsis)),
          DropdownMenuItem(value: 'anthropic', child: Text('Anthropic')),
          DropdownMenuItem(value: 'none', child: Text('None (no summaries)')),
        ],
        onChanged: (v) => setState(() => _provider = v ?? 'openai'),
      ),
      const SizedBox(height: 12),
      TextField(
        controller: _url,
        keyboardType: TextInputType.url,
        autocorrect: false,
        decoration: const InputDecoration(
            labelText: 'Model server address', hintText: 'http://host:8888/v1', border: OutlineInputBorder()),
      ),
      const SizedBox(height: 12),
      TextField(
        controller: _model,
        autocorrect: false,
        decoration: const InputDecoration(labelText: 'Model name', border: OutlineInputBorder()),
      ),
      const SizedBox(height: 12),
      TextField(
        controller: _key,
        obscureText: true,
        autocorrect: false,
        decoration: InputDecoration(
          labelText: 'API key',
          helperText: _hasKey ? 'A key is saved on your server. Leave blank to keep it.' : 'Optional for local models.',
          border: const OutlineInputBorder(),
        ),
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Turn off model "thinking"'),
        subtitle: const Text('Much faster on local reasoning models. Leave off for OpenAI, Groq and Anthropic.'),
        value: _noThink,
        onChanged: (v) => setState(() => _noThink = v),
      ),
      if (_running != null)
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Text(
            '${_runningSource == 'weights' ? 'Server is running' : 'Server reports'}: $_running'
            '${_match == false ? '\nThis is not the model name saved above.' : ''}',
            style: t.bodyMedium?.copyWith(color: _match == false ? Theme.of(context).colorScheme.error : null),
          ),
        ),
      if (_running != null && _match == false)
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton(
            onPressed: _busy ? null : () => setState(() => _model.text = _running!),
            child: const Text('Use this name (then Save model)'),
          ),
        ),
      if (_err != null) Text(_err!, style: t.bodyMedium?.copyWith(color: Theme.of(context).colorScheme.error)),
      if (_msg != null) Text(_msg!, style: t.bodyMedium),
      const SizedBox(height: 12),
      Wrap(spacing: 12, runSpacing: 8, children: [
        FilledButton(onPressed: _busy ? null : _save, child: const Text('Save model')),
        OutlinedButton(onPressed: _busy ? null : _test, child: Text(_busy ? 'Working…' : 'Test model')),
      ]),
    ]);
  }
}

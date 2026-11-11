import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/brand.dart';

/// Legal & About: non-affiliation notice, upstream MIT attribution, package licenses, policy links.
/// The MIT notice is REQUIRED by the upstream license; do not remove it.
class LegalPage extends StatelessWidget {
  const LegalPage({super.key});

  static const String _upstreamMit = '''MIT License

Copyright (c) 2024 Based Hardware Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.''';

  Future<void> _open(String url) => launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(title: const Text('Legal & About')),
      body: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          Text('${Brand.name} (${Brand.longName})', style: t.headlineSmall),
          const SizedBox(height: 12),
          Text(Brand.nonAffiliationNotice, style: t.bodyMedium),
          const SizedBox(height: 20),
          Text(Brand.upstreamCopyright, style: t.bodyMedium),
          const SizedBox(height: 20),
          Wrap(spacing: 8, runSpacing: 8, children: [
            OutlinedButton(onPressed: () => _open(Brand.privacyUrl), child: const Text('Privacy')),
            OutlinedButton(onPressed: () => _open(Brand.termsUrl), child: const Text('Terms')),
            OutlinedButton(onPressed: () => _open(Brand.sourceUrl), child: const Text('Source code')),
            OutlinedButton(
              onPressed: () => showLicensePage(context: context, applicationName: Brand.name),
              child: const Text('Open-source licenses'),
            ),
          ]),
          const SizedBox(height: 24),
          Text('Upstream license', style: t.titleSmall),
          const SizedBox(height: 8),
          SelectableText(_upstreamMit, style: t.bodySmall),
        ],
      ),
    );
  }
}

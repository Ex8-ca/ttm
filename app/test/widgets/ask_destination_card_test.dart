import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

import 'package:omi/pages/settings/ask_destination_card.dart';

void main() {
  Future<List<Map<String, dynamic>>> pump(WidgetTester tester, List<String> models) async {
    final calls = <Map<String, dynamic>>[];
    Future<http.Response?> api({
      required String url,
      required Map<String, String> headers,
      required String body,
      required String method,
      Duration? timeout,
    }) async {
      calls.add({'url': url, 'method': method, 'body': body.isEmpty ? null : jsonDecode(body)});
      if (url.endsWith('v1/ttm/settings') && method == 'GET') {
        return http.Response(
            jsonEncode({
              'ask': {'provider': 'hermes', 'base_url': 'http://h:6789/v1', 'model': '', 'has_key': true}
            }),
            200);
      }
      if (url.endsWith('ask-models')) return http.Response(jsonEncode({'models': models}), 200);
      return http.Response('{}', 200);
    }

    await tester.pumpWidget(MaterialApp(
        home: Scaffold(body: SingleChildScrollView(child: AskDestinationCard(apiCall: api, baseUrl: 'http://s/')))));
    await tester.pumpAndSettle();
    return calls;
  }

  testWidgets('Find models sends the typed endpoint and fills in the only model found', (tester) async {
    final calls = await pump(tester, ['hermes-agent']);
    await tester.tap(find.byTooltip('Find models'));
    await tester.pumpAndSettle();
    final lookup = calls.firstWhere((c) => (c['url'] as String).endsWith('ask-models'));
    expect(lookup['body'], {'provider': 'hermes', 'base_url': 'http://h:6789/v1'});
    expect(find.widgetWithText(TextField, 'hermes-agent'), findsOneWidget);
    expect(find.textContaining('Press Save'), findsOneWidget);
  });

  testWidgets('Find models lets you pick from several', (tester) async {
    await pump(tester, ['qwen-a', 'qwen-b']);
    await tester.tap(find.byTooltip('Find models'));
    await tester.pumpAndSettle();
    expect(find.text('Pick a model'), findsOneWidget);
    await tester.tap(find.text('qwen-b'));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(TextField, 'qwen-b'), findsOneWidget);
  });

  testWidgets('Find models says so when the endpoint lists nothing', (tester) async {
    await pump(tester, []);
    await tester.tap(find.byTooltip('Find models'));
    await tester.pumpAndSettle();
    expect(find.text('The endpoint listed no models.'), findsOneWidget);
  });
}

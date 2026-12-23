import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:little_nate/widgets/ai_dependent_fact_recap.dart';

Map<String, dynamic> _facts() {
  return {
    'username_fact': 'Username on this account: claude.',
    'token_balance_fact': 'Sanctuary token balance: 12.',
    'archetype': {'label': 'Lamplighter', 'look': 'warm light and ink'},
    'past_conversations': [
      for (var i = 0; i < 8; i++)
        {
          'speaker': 'Claude',
          'you': 'Turn $i about the lantern path and the open sky.',
          'little_nate': 'I hear the path you named in turn $i.',
          'at_label': 'Dec 22, 2026',
        },
    ],
    'images': [
      {
        'kind': 'panel',
        'url': '',
        'narrative': 'A lantern on a forest path.',
      },
    ],
  };
}

void main() {
  testWidgets('portal recap scrolls and minimizes so chat can stay visible',
      (tester) async {
    tester.view.physicalSize = const Size(400, 700);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Column(
            children: [
              AiDependentFactRecap(facts: _facts()),
              const Expanded(child: Text('chat area')),
            ],
          ),
        ),
      ),
    );

    expect(find.text('Portal recap'), findsOneWidget);
    expect(find.text('Expand'), findsOneWidget);
    expect(find.byType(Scrollbar), findsNothing);
    expect(find.text('chat area'), findsOneWidget);

    final minimized = tester.getSize(find.byType(AiDependentFactRecap));
    expect(minimized.height, lessThan(80));

    await tester.tap(find.text('Expand'));
    await tester.pump();

    expect(find.text('Minimize'), findsOneWidget);
    expect(find.byType(SingleChildScrollView), findsOneWidget);
    expect(find.byType(Scrollbar), findsOneWidget);
    expect(find.text('Past conversations'), findsOneWidget);
    expect(find.text('chat area'), findsOneWidget);
    final recapBox = tester.getSize(find.byType(AiDependentFactRecap));
    expect(recapBox.height, greaterThan(minimized.height));
    expect(recapBox.height, lessThan(280));

    await tester.tap(find.text('Minimize'));
    await tester.pump();

    expect(find.text('Expand'), findsOneWidget);
    expect(find.text('Past conversations'), findsNothing);
  });
}

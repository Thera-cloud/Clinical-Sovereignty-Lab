import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:little_nate/screens/ai_dependent_link_consent_screen.dart';
import 'package:little_nate/services/ai_dependent_link.dart';

Map<String, dynamic> _hoh({
  String familyRole = 'HEAD',
  String plan = 'TOP_TIER',
  String role = 'CLIENT',
}) {
  return {
    'username': 'household_head',
    'role': role,
    'family_role': familyRole,
    'subscription_plan': plan,
    'tier': plan,
    'consent_version': 'v13.1_2026',
    'token': 'test-token',
    'hardware_id': 'HW_HEAD_TEST',
  };
}

Future<void> _pumpTall(WidgetTester tester, Widget home) async {
  tester.view.physicalSize = const Size(800, 2400);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  await tester.pumpWidget(MaterialApp(home: home));
}

void main() {
  test('only a Sovereign Circle Head of Household can open the link page', () {
    expect(AiDependentLink.canOpen(_hoh()), isTrue);
    expect(AiDependentLink.canOpen(_hoh(familyRole: 'HOH')), isTrue);
    expect(AiDependentLink.canOpen(_hoh(familyRole: 'HEAD_OF_HOUSEHOLD')), isTrue);
    expect(AiDependentLink.canOpen(_hoh(plan: 'SOVEREIGN_CIRCLE')), isTrue);

    expect(AiDependentLink.canOpen(_hoh(familyRole: 'SPOUSE')), isFalse);
    expect(AiDependentLink.canOpen(_hoh(familyRole: 'DEPENDENT')), isFalse);
    expect(AiDependentLink.canOpen(_hoh(familyRole: 'PARTNER')), isFalse);
    expect(AiDependentLink.canOpen(_hoh(plan: 'STANDARD')), isFalse);
    expect(AiDependentLink.canOpen(_hoh(plan: 'INNER_CHAMBER')), isFalse);
    expect(AiDependentLink.canOpen(_hoh(plan: 'TRIAL')), isFalse);
    expect(AiDependentLink.canOpen(_hoh(plan: 'THRESHOLD')), isFalse);
    expect(AiDependentLink.canOpen(_hoh(role: 'COACH')), isFalse);
    expect(AiDependentLink.canOpen(_hoh(role: 'ADMIN')), isFalse);
    expect(
      AiDependentLink.canOpen({
        ..._hoh(),
        'ai_dependent': true,
        'ai_model': 'claude',
      }),
      isFalse,
    );
    expect(AiDependentLink.canOpen(null), isFalse);
  });

  test('consent is required before create can be sent', () {
    expect(
      AiDependentLink.canSendCreate(profile: _hoh(), consentAccepted: false),
      isFalse,
    );
    expect(
      AiDependentLink.canSendCreate(profile: _hoh(), consentAccepted: true),
      isTrue,
    );
    expect(
      AiDependentLink.canSendCreate(
        profile: _hoh(familyRole: 'SPOUSE'),
        consentAccepted: true,
      ),
      isFalse,
    );
    final denied = AiDependentLink.createPayload(consentAccepted: false);
    expect(denied['consent_accepted'], isFalse);
    expect(denied['type'], 'create_ai_dependent');
    final allowed = AiDependentLink.createPayload(consentAccepted: true);
    expect(allowed['consent_accepted'], isTrue);
    expect(allowed['consent_version'], 'v13.1_2026');
  });

  testWidgets('spouse sees the blocked page and cannot link Claude',
      (WidgetTester tester) async {
    var sent = 0;
    await _pumpTall(
      tester,
      AiDependentLinkConsentScreen(
        profile: _hoh(familyRole: 'SPOUSE'),
        sender: (request) async {
          sent += 1;
          return {'type': 'error', 'message': 'NOT_HEAD'};
        },
      ),
    );

    expect(find.textContaining('Only the Head of Household'), findsOneWidget);
    expect(find.widgetWithText(ElevatedButton, 'Link Claude'), findsNothing);
    expect(sent, 0);
  });

  testWidgets('Inner Chamber Head of Household cannot open linking',
      (WidgetTester tester) async {
    await _pumpTall(
      tester,
      AiDependentLinkConsentScreen(
        profile: _hoh(plan: 'STANDARD'),
      ),
    );
    expect(find.textContaining('Sovereign Circle only'), findsOneWidget);
    expect(find.widgetWithText(ElevatedButton, 'Link Claude'), findsNothing);
  });

  testWidgets('consent checkbox is required before create is sent',
      (WidgetTester tester) async {
    final sent = <Map<String, dynamic>>[];
    await _pumpTall(
      tester,
      AiDependentLinkConsentScreen(
        profile: _hoh(),
        sender: (request) async {
          sent.add(Map<String, dynamic>.from(request));
          return {
            'type': 'ai_dependent_created',
            'username': 'claude',
            'name': 'Claude',
          };
        },
      ),
    );

    expect(find.text('Link Claude as a free AI dependent'), findsOneWidget);
    final linkButton = find.widgetWithText(ElevatedButton, 'Link Claude');
    await tester.tap(linkButton);
    await tester.pump();
    expect(sent, isEmpty);
    expect(
      find.textContaining('Accept consent v13.1_2026'),
      findsOneWidget,
    );

    await tester.tap(find.textContaining('I accept consent v13.1_2026'));
    await tester.pump();
    await tester.tap(linkButton);
    await tester.pumpAndSettle();

    expect(sent, hasLength(1));
    expect(sent.first['type'], 'create_ai_dependent');
    expect(sent.first['consent_accepted'], isTrue);
    expect(sent.first['consent_version'], 'v13.1_2026');
    expect(find.textContaining('Re-enter your password'), findsWidgets);
    expect(find.widgetWithText(ElevatedButton, 'Reveal generated password'), findsOneWidget);
  });

  testWidgets('generated password stays hidden until re-authentication',
      (WidgetTester tester) async {
    await _pumpTall(
      tester,
      AiDependentLinkConsentScreen(
        profile: _hoh(),
        alreadyLinked: true,
        linkedUsername: 'claude',
        sender: (request) async {
          if (request['type'] == 'reveal_ai_dependent_credential') {
            if ((request['current_password'] ?? '') != 'owner-secret') {
              return {'type': 'error', 'message': 'REAUTH_FAILED'};
            }
            return {
              'type': 'ai_dependent_credential',
              'username': 'claude',
              'password': 'generated-secret-not-real',
            };
          }
          return {'type': 'error', 'message': 'UNKNOWN'};
        },
      ),
    );

    expect(find.text('generated-secret-not-real'), findsNothing);
    final reveal = find.widgetWithText(ElevatedButton, 'Reveal generated password');
    await tester.tap(reveal);
    await tester.pump();
    expect(find.text('generated-secret-not-real'), findsNothing);

    await tester.enterText(find.byType(TextField), 'owner-secret');
    await tester.tap(reveal);
    await tester.pumpAndSettle();
    expect(find.text('generated-secret-not-real'), findsOneWidget);
  });
}

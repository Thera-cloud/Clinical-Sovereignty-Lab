import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:little_nate/screens/night_school_lessons_tab.dart';
import 'package:little_nate/screens/night_school_screen.dart';

const _confirm = 'Approved. Little Nate can now use this lesson with other clients.';

late List<Map<String, dynamic>> pending;
late int approveCalls;
late int extraTotal;
Duration listDelay = Duration.zero;

Map<String, dynamic> _lesson(String id) => {
      'id': id,
      'draft': 'A client learned to pause before answering.',
      'explanation': 'This is a shareable coaching note.',
      'source': 'conversation',
      'learned_at': '2026-12-21T12:00:00Z',
    };

class _LessonHttpOverrides extends HttpOverrides {
  @override
  HttpClient createHttpClient(SecurityContext? context) => _LessonHttpClient();
}

class _LessonHttpClient extends Fake implements HttpClient {
  @override
  Future<HttpClientRequest> openUrl(String method, Uri url) async {
    return _LessonHttpRequest(method, url);
  }

  @override
  void close({bool force = false}) {}
}

class _LessonHttpRequest extends Fake implements HttpClientRequest {
  _LessonHttpRequest(this.method, this.uri);

  @override
  final String method;
  @override
  final Uri uri;
  @override
  final HttpHeaders headers = _FakeHeaders();
  final BytesBuilder _body = BytesBuilder();

  @override
  Encoding encoding = utf8;
  @override
  bool bufferOutput = true;
  @override
  int contentLength = -1;
  @override
  bool followRedirects = true;
  @override
  int maxRedirects = 5;
  @override
  bool persistentConnection = true;

  @override
  void add(List<int> data) => _body.add(data);

  @override
  Future<void> addStream(Stream<List<int>> stream) async {
    await for (final chunk in stream) {
      _body.add(chunk);
    }
  }

  @override
  Future<HttpClientResponse> close() async {
    if (method == 'GET' && uri.path == '/api/night-school/lessons') {
      if (listDelay > Duration.zero) {
        await Future<void>.delayed(listDelay);
      }
      return _LessonHttpResponse(200, {
        'lessons': pending,
        'total': pending.length + extraTotal,
        'sharing_enabled': true,
      });
    }
    if (method == 'POST' && uri.path.endsWith('/approve')) {
      approveCalls += 1;
      final id = uri.path.split('/')[4];
      pending.removeWhere((item) => item['id'] == id);
      return _LessonHttpResponse(200, {'approved': true, 'text': 'ok'});
    }
    if (method == 'GET' && uri.path == '/api/night-school/wisdom') {
      return _LessonHttpResponse(200, {'entries': []});
    }
    if (method == 'GET' && uri.path == '/api/night-school/versions') {
      return _LessonHttpResponse(200, {'versions': []});
    }
    if (method == 'GET' && uri.path == '/api/night-school/stats') {
      return _LessonHttpResponse(200, {'total': 0});
    }
    return _LessonHttpResponse(404, {'detail': 'missing'});
  }
}

class _LessonHttpResponse extends Fake implements HttpClientResponse {
  _LessonHttpResponse(this.statusCode, Map<String, dynamic> body)
      : _bytes = Uint8List.fromList(utf8.encode(jsonEncode(body)));

  final Uint8List _bytes;

  @override
  final int statusCode;
  @override
  final HttpHeaders headers = _FakeHeaders();
  @override
  int get contentLength => _bytes.length;
  @override
  bool get isRedirect => false;
  @override
  bool get persistentConnection => false;
  @override
  String get reasonPhrase => 'OK';
  @override
  List<RedirectInfo> get redirects => const [];
  @override
  HttpClientResponseCompressionState get compressionState =>
      HttpClientResponseCompressionState.notCompressed;

  Stream<Uint8List> get _stream => Stream<Uint8List>.fromIterable([_bytes]);

  @override
  StreamSubscription<Uint8List> listen(
    void Function(Uint8List event)? onData, {
    Function? onError,
    void Function()? onDone,
    bool? cancelOnError,
  }) {
    return _stream.listen(
      onData,
      onError: onError,
      onDone: onDone,
      cancelOnError: cancelOnError,
    );
  }
}

class _FakeHeaders extends Fake implements HttpHeaders {
  @override
  void set(String name, Object value, {bool preserveHeaderCase = false}) {}

  @override
  void add(String name, Object value, {bool preserveHeaderCase = false}) {}

  @override
  List<String>? operator [](String name) => const [];

  @override
  void forEach(void Function(String name, List<String> values) action) {}
}

void main() {
  setUp(() {
    pending = [_lesson('lesson-1'), _lesson('lesson-2')];
    approveCalls = 0;
    extraTotal = 0;
    listDelay = Duration.zero;
    HttpOverrides.global = _LessonHttpOverrides();
  });

  tearDown(() {
    HttpOverrides.global = null;
  });

  Future<void> pumpLessons(WidgetTester tester) async {
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: NightSchoolLessonsTab(
          baseUrl: 'https://api.sovereignsanctuary.net',
          headers: const {},
        ),
      ),
    ));
    await tester.pump();
    await tester.pump();
  }

  testWidgets('one approval shows the confirmation once, then it clears',
      (tester) async {
    await pumpLessons(tester);
    expect(find.text('Approve and share'), findsNWidgets(2));

    await tester.tap(find.text('Approve and share').first);
    await tester.pump();
    await tester.pump();

    expect(approveCalls, 1);
    expect(find.text(_confirm), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text(_confirm), findsOneWidget);
    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
    expect(find.text(_confirm), findsNothing);

    await tester.pump(const Duration(seconds: 8));
    expect(find.text(_confirm), findsNothing);
    expect(approveCalls, 1);
  });

  testWidgets('confirmation stays gone after a slow queue reload', (tester) async {
    pending = [_lesson('lesson-1')];
    extraTotal = 10;
    await pumpLessons(tester);

    pending = [];
    extraTotal = 10;
    listDelay = const Duration(seconds: 2);
    await tester.tap(find.text('Approve and share'));
    await tester.pump();
    await tester.pump();
    expect(find.text(_confirm), findsOneWidget);

    await tester.pump(const Duration(seconds: 2));
    await tester.pump();
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpAndSettle();
    expect(find.text(_confirm), findsNothing);
    expect(approveCalls, 1);
  });

  testWidgets('Night School parent rebuilds do not revive the confirmation',
      (tester) async {
    await tester.pumpWidget(MaterialApp(
      home: NightSchoolScreen(profile: const {
        'username': 'CoachN',
        'role': 'COACH',
        'token': 'test-token',
      }),
    ));
    await tester.pump();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.text('Approve and share'), findsNWidgets(2));
    await tester.tap(find.text('Approve and share').first);
    await tester.pump();
    await tester.pump();
    expect(find.text(_confirm), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text(_confirm), findsOneWidget);
    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
    expect(find.text(_confirm), findsNothing);

    await tester.tap(find.text('Wisdom Entries'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Lessons'));
    await tester.pumpAndSettle();
    expect(find.text(_confirm), findsNothing);
    expect(approveCalls, 1);
  });

  testWidgets('nested Coach Command routes still clear one confirmation',
      (tester) async {
    final semantics = tester.ensureSemantics();

    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: Builder(
          builder: (context) => TextButton(
            onPressed: () {
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (_) => Scaffold(
                    appBar: AppBar(title: const Text('Settings')),
                    body: Builder(
                      builder: (settingsContext) => TextButton(
                        onPressed: () {
                          Navigator.push(
                            settingsContext,
                            MaterialPageRoute(
                              builder: (_) => const NightSchoolScreen(profile: {
                                'username': 'CoachN',
                                'role': 'COACH',
                                'token': 'test-token',
                              }),
                            ),
                          );
                        },
                        child: const Text('Night School'),
                      ),
                    ),
                  ),
                ),
              );
            },
            child: const Text('Open Settings'),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('Open Settings'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Night School'));
    await tester.pump();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.text('Approve and share'), findsNWidgets(2));
    await tester.tap(find.text('Approve and share').first);
    await tester.pump();
    await tester.pump();
    expect(find.text(_confirm), findsWidgets);

    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
    expect(find.text(_confirm), findsNothing);
    expect(approveCalls, 1);
    semantics.dispose();
  });

  testWidgets('a second approval replaces the confirmation instead of queueing it',
      (tester) async {
    await pumpLessons(tester);

    await tester.tap(find.text('Approve and share').first);
    await tester.pump();
    await tester.pump();
    expect(find.text(_confirm), findsOneWidget);

    await tester.tap(find.text('Approve and share').first);
    await tester.pump();
    await tester.pump();
    expect(approveCalls, 2);
    expect(find.text(_confirm), findsOneWidget);

    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
    expect(find.text(_confirm), findsNothing);

    await tester.pump(const Duration(seconds: 8));
    expect(find.text(_confirm), findsNothing);
  });
}

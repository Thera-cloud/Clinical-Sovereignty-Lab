// Night School, Lessons: CoachN reviews what Little Nate learned with one
// client before it can be used with any other client. The server checks the
// account on every call; this screen only presents the queue.

import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

class _Design {
  static const bgChamber = Color(0xFF0A0A0A);
  static const bgElevated = Color(0xFF111111);
  static const gold = Color(0xFFC9A962);
  static const cyan = Color(0xFF4ECDC4);
  static const purple = Color(0xFF9D4EDD);
  static const red = Color(0xFFEF4444);
  static const textPrimary = Color(0xFFFFFFFF);
  static const textSecondary = Color(0xFFA0A0A0);
  static const border = Color(0xFF252525);
}

const _pageSize = 10;

const _sourceNames = {
  'conversation': 'Conversation',
  'sanctuary': 'Family Sanctuary',
  'coaching': 'Coach note',
  'coach_dojo': 'Coach DOJO share',
  'coaching_mesh': 'Group training session',
  'classroom': 'Classroom',
  'community': 'Community',
  'night_school': 'Night School',
  'live_session': 'Live session notes',
  'session': 'Live session notes',
  'assessment': 'Assessment',
};

class _LessonRejected implements Exception {
  final String message;
  _LessonRejected(this.message);
}

class NightSchoolLessonsTab extends StatefulWidget {
  final String baseUrl;
  final Map<String, String> headers;

  const NightSchoolLessonsTab({super.key, required this.baseUrl, required this.headers});

  @override
  State<NightSchoolLessonsTab> createState() => _NightSchoolLessonsTabState();
}

class _NightSchoolLessonsTabState extends State<NightSchoolLessonsTab>
    with AutomaticKeepAliveClientMixin {
  List<Map<String, dynamic>> _lessons = [];
  final Map<String, TextEditingController> _texts = {};
  final Map<String, String> _notices = {};
  final Set<String> _busy = {};
  int _total = 0;
  int _offset = 0;
  bool _loading = false;
  bool _sharingEnabled = true;
  String? _error;
  String? _banner;
  bool _bannerFailed = false;
  Timer? _bannerTimer;

  @override
  bool get wantKeepAlive => true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _bannerTimer?.cancel();
    _clearTexts();
    super.dispose();
  }

  void _clearTexts() {
    for (final c in _texts.values) {
      c.dispose();
    }
    _texts.clear();
    _notices.clear();
  }

  Future<Map<String, dynamic>> _call(String path, {Map<String, dynamic>? body}) async {
    final uri = Uri.parse('${widget.baseUrl}/api/night-school$path');
    final request = body == null
        ? http.get(uri, headers: widget.headers)
        : http.post(uri, headers: widget.headers, body: jsonEncode(body));
    final resp = await request.timeout(const Duration(seconds: 45));
    dynamic data;
    try {
      data = jsonDecode(utf8.decode(resp.bodyBytes));
    } catch (_) {
      data = null;
    }
    if (resp.statusCode >= 200 && resp.statusCode < 300 && data is Map) {
      return Map<String, dynamic>.from(data);
    }
    final detail = data is Map ? data['detail'] : null;
    throw _LessonRejected(
      detail is String ? detail : 'The server did not accept that (${resp.statusCode}).',
    );
  }

  String _plain(Object e) => e is _LessonRejected
      ? e.message
      : 'Could not reach the server. Check your connection and try again.';

  Future<void> _load({int offset = 0}) async {
    if (_loading) return;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data = await _call('/lessons?limit=$_pageSize&offset=$offset');
      if (!mounted) return;
      final lessons = (data['lessons'] as List? ?? [])
          .map((e) => Map<String, dynamic>.from(e as Map))
          .toList();
      setState(() {
        _clearTexts();
        _lessons = lessons;
        _total = (data['total'] as num?)?.toInt() ?? lessons.length;
        _offset = offset;
        _sharingEnabled = data['sharing_enabled'] != false;
        for (final l in lessons) {
          _texts['${l['id']}'] = TextEditingController(text: '${l['draft'] ?? ''}');
        }
      });
    } catch (e) {
      if (mounted) setState(() => _error = _plain(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _say(String message, {bool failed = false}) {
    if (!mounted) return;
    // One approval must show this once. ScaffoldMessenger queues SnackBars on
    // the shared Coach Command messenger, so the same line kept filling the
    // bottom of the screen. Keep the confirmation on this tab and replace it.
    ScaffoldMessenger.maybeOf(context)?.clearSnackBars();
    _bannerTimer?.cancel();
    setState(() {
      _banner = message;
      _bannerFailed = failed;
    });
    _bannerTimer = Timer(const Duration(seconds: 4), () {
      if (!mounted) return;
      setState(() => _banner = null);
    });
  }

  Widget _withBanner(Widget child) {
    if (_banner == null) return child;
    return Column(children: [
      Expanded(child: child),
      Material(
        color: _bannerFailed ? _Design.red : _Design.cyan,
        child: SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 14, 16, 14),
            child: Align(
              alignment: Alignment.centerLeft,
              child: Text(
                _banner!,
                style: TextStyle(
                  color: _bannerFailed ? Colors.white : Colors.black,
                  fontSize: 14,
                ),
              ),
            ),
          ),
        ),
      ),
    ]);
  }

  void _remove(String id) {
    setState(() {
      _lessons.removeWhere((l) => '${l['id']}' == id);
      _notices.remove(id);
      _total = _total > 0 ? _total - 1 : 0;
    });
    // The field may still be on screen for this frame.
    final controller = _texts.remove(id);
    WidgetsBinding.instance.addPostFrameCallback((_) => controller?.dispose());
    if (_lessons.isEmpty && _total > 0) _load();
  }

  Future<void> _approve(String id) async {
    if (_busy.contains(id)) return;
    setState(() => _busy.add(id));
    try {
      final result = await _call('/lessons/$id/approve', body: {'text': _texts[id]?.text ?? ''});
      if (!mounted) return;
      if (result['approved'] == true) {
        _remove(id);
        _say('Approved. Little Nate can now use this lesson with other clients.');
      } else {
        setState(() {
          _texts[id]?.text = '${result['text'] ?? ''}';
          _notices[id] =
              'Not shared yet. I removed identifying details from your text. Check it, then approve again.';
        });
      }
    } catch (e) {
      _say(_plain(e), failed: true);
    } finally {
      if (mounted) setState(() => _busy.remove(id));
    }
  }

  Future<void> _reject(String id) async {
    if (_busy.contains(id)) return;
    final reason = await showDialog<String>(context: context, builder: (_) => const _RejectDialog());
    if (reason == null || !mounted) return;
    setState(() => _busy.add(id));
    try {
      await _call('/lessons/$id/reject', body: {'reason': reason});
      if (!mounted) return;
      _remove(id);
      _say('Rejected. This lesson will not be shared.');
    } catch (e) {
      _say(_plain(e), failed: true);
    } finally {
      if (mounted) setState(() => _busy.remove(id));
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    if (_loading) {
      return _withBanner(const Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          CircularProgressIndicator(color: _Design.gold),
          SizedBox(height: 16),
          Text('Little Nate is preparing the lessons...',
              style: TextStyle(color: _Design.textSecondary)),
        ]),
      ));
    }
    if (_error != null) {
      return _withBanner(Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const Icon(Icons.error_outline, color: _Design.red, size: 48),
            const SizedBox(height: 16),
            Text(_error!,
                style: const TextStyle(color: _Design.textPrimary), textAlign: TextAlign.center),
            const SizedBox(height: 16),
            ElevatedButton(
              onPressed: () => _load(offset: _offset),
              style: ElevatedButton.styleFrom(
                  backgroundColor: _Design.gold, foregroundColor: Colors.black),
              child: const Text('Retry'),
            ),
          ]),
        ),
      ));
    }
    return _withBanner(Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 860),
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            _buildHeader(),
            if (_lessons.isEmpty)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 64),
                child: Column(children: [
                  Icon(Icons.done_all, color: _Design.cyan, size: 48),
                  SizedBox(height: 16),
                  Text('No lessons are waiting for you.',
                      style: TextStyle(color: _Design.textSecondary)),
                ]),
              ),
            for (final lesson in _lessons) _buildLesson(lesson),
            if (_total > _pageSize || _offset > 0) _buildPager(),
          ],
        ),
      ),
    ));
  }

  Widget _buildHeader() {
    return Padding(
      padding: const EdgeInsets.only(bottom: 16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Expanded(
            child: Text(
              _total == 1 ? '1 lesson waiting' : '$_total lessons waiting',
              style: const TextStyle(
                  color: _Design.textPrimary, fontSize: 18, fontWeight: FontWeight.w600),
            ),
          ),
          IconButton(
            tooltip: 'Refresh',
            icon: const Icon(Icons.refresh, color: _Design.gold),
            onPressed: () => _load(),
          ),
        ]),
        const SizedBox(height: 4),
        const Text(
          'Nothing here is used with other clients until you approve it. Known names, contact '
          'details and similar are removed first, but nicknames, places, employers, schools and '
          'recognizable events can slip through. Read each lesson before you approve it.',
          style: TextStyle(color: _Design.textSecondary, fontSize: 13, height: 1.4),
        ),
        if (!_sharingEnabled) ...[
          const SizedBox(height: 12),
          const Text('Sharing is turned off on the server, so approving is not available now.',
              style: TextStyle(color: _Design.gold, fontSize: 13)),
        ],
      ]),
    );
  }

  Widget _buildLesson(Map<String, dynamic> lesson) {
    final id = '${lesson['id']}';
    final busy = _busy.contains(id);
    final source = '${lesson['source'] ?? ''}';
    final ai = '${lesson['ai_source'] ?? ''}';
    final learned = DateTime.tryParse('${lesson['learned_at'] ?? ''}')?.toLocal();
    final notice = _notices[id];
    return Container(
      key: ValueKey(id),
      margin: const EdgeInsets.only(bottom: 16),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: _Design.bgElevated,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: _Design.border),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(
          [
            _sourceNames[source] ?? 'Other',
            if (learned != null) MaterialLocalizations.of(context).formatMediumDate(learned),
          ].join('  ·  '),
          style: const TextStyle(color: _Design.textSecondary, fontSize: 12),
        ),
        if (ai.isNotEmpty) ...[
          const SizedBox(height: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(6),
              border: Border.all(color: _Design.purple),
            ),
            child: Text(
              'From an AI account${ai == 'ai' ? '' : ' (${ai[0].toUpperCase()}${ai.substring(1)})'}, not a person',
              style: const TextStyle(color: _Design.textPrimary, fontSize: 12),
            ),
          ),
        ],
        const SizedBox(height: 12),
        const Text('LITTLE NATE EXPLAINS',
            style: TextStyle(color: _Design.cyan, fontSize: 11, letterSpacing: 1.2)),
        const SizedBox(height: 4),
        Text('${lesson['explanation'] ?? ''}',
            style: const TextStyle(color: _Design.textPrimary, fontSize: 14, height: 1.4)),
        const SizedBox(height: 16),
        TextField(
          controller: _texts[id],
          enabled: !busy,
          minLines: 2,
          maxLines: 16,
          maxLength: 6000,
          style: const TextStyle(color: _Design.textPrimary, fontSize: 14, height: 1.4),
          decoration: const InputDecoration(
            labelText: 'Text to share (you can edit it)',
            labelStyle: TextStyle(color: _Design.gold),
            counterStyle: TextStyle(color: _Design.textSecondary),
            filled: true,
            fillColor: _Design.bgChamber,
            border: OutlineInputBorder(),
            enabledBorder: OutlineInputBorder(borderSide: BorderSide(color: _Design.border)),
            focusedBorder: OutlineInputBorder(borderSide: BorderSide(color: _Design.gold)),
          ),
        ),
        if (lesson['truncated'] == true)
          const Text('This lesson was longer. Only the text above would be shared.',
              style: TextStyle(color: _Design.textSecondary, fontSize: 12)),
        if (notice != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(notice, style: const TextStyle(color: _Design.gold, fontSize: 13)),
          ),
        const SizedBox(height: 12),
        Wrap(spacing: 12, runSpacing: 8, children: [
          ElevatedButton(
            onPressed: busy || !_sharingEnabled ? null : () => _approve(id),
            style: ElevatedButton.styleFrom(
                backgroundColor: _Design.gold, foregroundColor: Colors.black),
            child: Text(busy ? 'Saving...' : 'Approve and share'),
          ),
          OutlinedButton(
            onPressed: busy ? null : () => _reject(id),
            style: OutlinedButton.styleFrom(
                foregroundColor: _Design.red, side: const BorderSide(color: _Design.red)),
            child: const Text('Reject'),
          ),
        ]),
      ]),
    );
  }

  Widget _buildPager() {
    final hasNext = _offset + _lessons.length < _total;
    return Row(mainAxisAlignment: MainAxisAlignment.center, children: [
      if (_offset > 0)
        TextButton(
          onPressed: () => _load(offset: _offset > _pageSize ? _offset - _pageSize : 0),
          child: const Text('Previous', style: TextStyle(color: _Design.gold)),
        ),
      if (hasNext)
        TextButton(
          // Lessons decided on this page have left the queue, so the next page starts sooner.
          onPressed: () => _load(offset: _offset + _lessons.length),
          child: const Text('Next', style: TextStyle(color: _Design.gold)),
        ),
    ]);
  }
}

class _RejectDialog extends StatefulWidget {
  const _RejectDialog();

  @override
  State<_RejectDialog> createState() => _RejectDialogState();
}

class _RejectDialogState extends State<_RejectDialog> {
  final _reason = TextEditingController();

  @override
  void dispose() {
    _reason.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      backgroundColor: _Design.bgElevated,
      title: const Text('Reject this lesson?', style: TextStyle(color: _Design.textPrimary)),
      content: Column(mainAxisSize: MainAxisSize.min, children: [
        const Text(
          'It will not be shared with other clients. What Little Nate already remembers privately '
          'with that client does not change.',
          style: TextStyle(color: _Design.textSecondary, height: 1.4),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _reason,
          maxLength: 400,
          style: const TextStyle(color: _Design.textPrimary),
          decoration: const InputDecoration(
            labelText: 'Reason (optional)',
            labelStyle: TextStyle(color: _Design.textSecondary),
            counterStyle: TextStyle(color: _Design.textSecondary),
          ),
        ),
      ]),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Cancel', style: TextStyle(color: _Design.textSecondary)),
        ),
        TextButton(
          onPressed: () => Navigator.pop(context, _reason.text.trim()),
          child: const Text('Reject', style: TextStyle(color: _Design.red)),
        ),
      ],
    );
  }
}

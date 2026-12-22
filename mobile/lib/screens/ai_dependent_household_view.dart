import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:share_plus/share_plus.dart';

import '../config/app_config.dart';
import '../widgets/thera_panel_image.dart';

/// Head of Household view of one AI dependent's Little Nate conversations and images.
/// The copy action is for the HoH's own Claude app, outside Sovereign Sanctuary.
class AiDependentHouseholdView extends StatefulWidget {
  final Map<String, dynamic> profile;
  final Map<String, dynamic> member;

  const AiDependentHouseholdView({
    super.key,
    required this.profile,
    required this.member,
  });

  @override
  State<AiDependentHouseholdView> createState() => _AiDependentHouseholdViewState();
}

class _AiDependentHouseholdViewState extends State<AiDependentHouseholdView> {
  bool _loading = true;
  String _error = '';
  Map<String, dynamic> _body = {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  String get _memberName {
    final name = (widget.member['name'] ?? '').toString().trim();
    if (name.isNotEmpty) return name;
    return (widget.member['username'] ?? 'AI dependent').toString();
  }

  Future<void> _load() async {
    final ref = (widget.member['username'] ?? widget.member['id'] ?? '')
        .toString()
        .trim();
    final token = (widget.profile['token'] ?? '').toString();
    if (ref.isEmpty || token.isEmpty) {
      setState(() {
        _loading = false;
        _error = 'This household view needs a signed-in Head of Household.';
      });
      return;
    }
    try {
      final uri = Uri.parse(
        '${AppConfig.apiBaseUrl}/api/client/family/ai-dependent/${Uri.encodeComponent(ref)}/view',
      );
      final resp = await http.get(uri, headers: {
        'Authorization': 'Bearer $token',
        'Accept': 'application/json',
      });
      if (!mounted) return;
      if (resp.statusCode != 200) {
        var detail = 'The household view could not be opened.';
        try {
          final decoded = jsonDecode(resp.body);
          if (decoded is Map && decoded['detail'] != null) {
            detail = decoded['detail'].toString();
          }
        } catch (_) {}
        setState(() {
          _loading = false;
          _error = detail;
        });
        return;
      }
      final decoded = jsonDecode(resp.body);
      setState(() {
        _loading = false;
        _body = decoded is Map ? Map<String, dynamic>.from(decoded) : {};
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = 'The household view could not be opened.';
      });
    }
  }

  Future<void> _copyForClaude() async {
    final text = (_body['claude_discussion_text'] ?? '').toString();
    if (text.isEmpty) return;
    await Clipboard.setData(ClipboardData(text: text));
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('Copied. Paste it into the Claude app.')),
    );
  }

  List<Map<String, dynamic>> _rows(dynamic raw) {
    if (raw is! List) return const [];
    return raw.whereType<Map>().map((row) => Map<String, dynamic>.from(row)).toList();
  }

  Widget _imageBlock(String title, List<Map<String, dynamic>> images) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(title,
            style: const TextStyle(
                color: Color(0xFF4ECDC4),
                fontSize: 12,
                fontWeight: FontWeight.bold,
                letterSpacing: 1.1)),
        const SizedBox(height: 8),
        if (images.isEmpty)
          const Text('None yet.', style: TextStyle(color: Colors.white54, fontSize: 13))
        else
          ...images.map((image) {
            final url = (image['r2_url'] ?? '').toString().trim();
            final note = (image['creation_note'] ?? '').toString().trim();
            final when = (image['generated_at'] ?? '').toString();
            final stamp = when.length >= 16 ? when.substring(0, 16).replaceAll('T', ' ') : when;
            return Padding(
              padding: const EdgeInsets.only(bottom: 16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (stamp.isNotEmpty)
                    Text(stamp, style: const TextStyle(color: Color(0xFF8B7355), fontSize: 11)),
                  const SizedBox(height: 6),
                  if (url.isNotEmpty) TheraPanelImage(url: url, height: 220),
                  if (note.isNotEmpty) ...[
                    const SizedBox(height: 6),
                    SelectableText(note,
                        style: const TextStyle(color: Colors.white70, fontSize: 13, height: 1.35)),
                  ],
                ],
              ),
            );
          }),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final conversations = _rows(_body['conversations']);
    final images = _body['thera_images'];
    final recent = images is Map ? _rows(images['most_recent']) : <Map<String, dynamic>>[];
    final week = images is Map ? _rows(images['this_week']) : <Map<String, dynamic>>[];
    return Scaffold(
      backgroundColor: const Color(0xFF050505),
      appBar: AppBar(
        backgroundColor: const Color(0xFF0A0A0A),
        foregroundColor: const Color(0xFFC9A962),
        title: Text(_memberName,
            style: const TextStyle(color: Color(0xFFC9A962), fontSize: 18)),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator(color: Color(0xFFC9A962)))
          : _error.isNotEmpty
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Text(_error,
                        textAlign: TextAlign.center,
                        style: const TextStyle(color: Colors.white70, fontSize: 15)),
                  ),
                )
              : ListView(
                  padding: const EdgeInsets.all(16),
                  children: [
                    const Text(
                      'These are this AI dependent\'s Little Nate conversations and Theraworld images. Copy them into the Claude app, outside Sovereign Sanctuary. You choose what to ask.',
                      style: TextStyle(color: Colors.white70, fontSize: 13, height: 1.4),
                    ),
                    const SizedBox(height: 12),
                    Wrap(
                      spacing: 8,
                      children: [
                        ElevatedButton(
                          onPressed: _copyForClaude,
                          style: ElevatedButton.styleFrom(
                            backgroundColor: const Color(0xFFC9A962),
                            foregroundColor: const Color(0xFF050505),
                          ),
                          child: const Text('Copy for Claude'),
                        ),
                        OutlinedButton(
                          onPressed: () {
                            final text = (_body['claude_discussion_text'] ?? '').toString();
                            if (text.isEmpty) return;
                            Share.share(text);
                          },
                          style: OutlinedButton.styleFrom(
                            foregroundColor: const Color(0xFFC9A962),
                          ),
                          child: const Text('Share'),
                        ),
                      ],
                    ),
                    const SizedBox(height: 20),
                    const Text('CONVERSATIONS',
                        style: TextStyle(
                            color: Color(0xFFC9A962),
                            fontSize: 12,
                            fontWeight: FontWeight.bold,
                            letterSpacing: 1.1)),
                    const SizedBox(height: 8),
                    if (conversations.isEmpty)
                      const Text('No conversations yet.',
                          style: TextStyle(color: Colors.white54, fontSize: 13))
                    else
                      ...conversations.map((turn) {
                        final when = (turn['timestamp'] ?? '').toString();
                        final stamp =
                            when.length >= 16 ? when.substring(0, 16).replaceAll('T', ' ') : when;
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 12),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              if (stamp.isNotEmpty)
                                Text(stamp,
                                    style: const TextStyle(color: Color(0xFF8B7355), fontSize: 11)),
                              if ((turn['user'] ?? '').toString().isNotEmpty)
                                SelectableText(turn['user'].toString(),
                                    style: const TextStyle(color: Colors.white, fontSize: 14, height: 1.35)),
                              if ((turn['ai'] ?? '').toString().isNotEmpty)
                                SelectableText(turn['ai'].toString(),
                                    style: const TextStyle(color: Color(0xFF4ECDC4), fontSize: 14, height: 1.35)),
                            ],
                          ),
                        );
                      }),
                    const SizedBox(height: 12),
                    _imageBlock('MOST RECENT IMAGES', recent),
                    const SizedBox(height: 8),
                    _imageBlock('THIS WEEK', week),
                  ],
                ),
    );
  }
}

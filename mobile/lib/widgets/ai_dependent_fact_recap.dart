import 'package:flutter/material.dart';

import 'thera_panel_image.dart';

/// Facts for an AI dependent at login. No instructions and no scripted reply.
/// The recap stays inside a short window so the welcome card and chat stay visible.
class AiDependentFactRecap extends StatefulWidget {
  final Map<String, dynamic> facts;

  const AiDependentFactRecap({super.key, required this.facts});

  @override
  State<AiDependentFactRecap> createState() => _AiDependentFactRecapState();
}

class _AiDependentFactRecapState extends State<AiDependentFactRecap> {
  bool _minimized = true;
  final ScrollController _scroll = ScrollController();

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final facts = widget.facts;
    final conversations = facts['past_conversations'];
    final images = facts['images'];
    final archetype = facts['archetype'];
    final maxBody = (MediaQuery.sizeOf(context).height * 0.22).clamp(112.0, 168.0);
    return Semantics(
      container: true,
      child: Container(
        margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
        padding: const EdgeInsets.fromLTRB(14, 8, 8, 8),
        clipBehavior: Clip.hardEdge,
        decoration: BoxDecoration(
          color: const Color(0xFF0A0A1A),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: const Color(0xFFC9A962).withOpacity(0.5)),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Expanded(
                  child: Text(
                    'Portal recap',
                    style: TextStyle(
                      color: Color(0xFFE8D5A3),
                      fontSize: 14,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                TextButton(
                  onPressed: () => setState(() => _minimized = !_minimized),
                  child: Text(
                    _minimized ? 'Expand' : 'Minimize',
                    style: const TextStyle(color: Color(0xFFC9A962), fontSize: 12),
                  ),
                ),
              ],
            ),
            if (!_minimized)
              SizedBox(
                height: maxBody,
                child: Scrollbar(
                  controller: _scroll,
                  thumbVisibility: true,
                  child: SingleChildScrollView(
                    controller: _scroll,
                    primary: false,
                    padding: const EdgeInsets.only(right: 10),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Text(
                          'Facts from this account.',
                          style: TextStyle(color: Colors.white38, fontSize: 11),
                        ),
                        const SizedBox(height: 8),
                        _fact(facts['username_fact']),
                        _fact(facts['model_fact']),
                        _fact(facts['token_balance_fact']),
                        _fact(facts['recent_usage_fact']),
                        _fact(facts['login_window_fact']),
                        _fact(facts['who_can_see']),
                        const SizedBox(height: 8),
                        const Text(
                          'Archetype',
                          style: TextStyle(color: Color(0xFFC9A962), fontSize: 12),
                        ),
                        if (facts['archetype_fact'] != null)
                          _fact(facts['archetype_fact'])
                        else if (archetype is Map) ...[
                          _fact(_labeled('Archetype', archetype['label'])),
                          _fact(_labeled('Look', archetype['look'])),
                        ],
                        const SizedBox(height: 8),
                        const Text(
                          'Past conversations',
                          style: TextStyle(color: Color(0xFFC9A962), fontSize: 12),
                        ),
                        if (facts['past_conversations_fact'] != null)
                          _fact(facts['past_conversations_fact'])
                        else if (conversations is List)
                          for (final row in conversations)
                            if (row is Map) _conversation(row),
                        if (facts['images_fact'] != null) ...[
                          const SizedBox(height: 8),
                          const Text(
                            'Images',
                            style: TextStyle(color: Color(0xFFC9A962), fontSize: 12),
                          ),
                          _fact(facts['images_fact']),
                        ],
                      ],
                    ),
                  ),
                ),
              ),
            // Flutter web paints Thera-World stills black inside this short
            // scroll, so the pictures sit under the facts instead of in it.
            if (!_minimized && facts['images_fact'] == null && images is List) ...[
              const SizedBox(height: 8),
              const Text(
                'Images',
                style: TextStyle(color: Color(0xFFC9A962), fontSize: 12),
              ),
              for (final row in images.take(2))
                if (row is Map) _image(row),
            ],
          ],
        ),
      ),
    );
  }

  static String? _labeled(String name, dynamic value) {
    final text = value?.toString() ?? '';
    if (text.isEmpty) return null;
    return '$name: $text';
  }

  Widget _fact(dynamic value) {
    final text = value?.toString() ?? '';
    if (text.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 4),
      child: Text(
        text,
        style: const TextStyle(color: Colors.white70, fontSize: 12, height: 1.35),
      ),
    );
  }

  Widget _conversation(Map row) {
    final speaker = row['speaker']?.toString() ?? 'Client';
    final when = row['at_label']?.toString() ?? '';
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (when.isNotEmpty)
            Text(when, style: const TextStyle(color: Colors.white38, fontSize: 11)),
          Text(
            '$speaker: ${row['you'] ?? ''}',
            style: const TextStyle(color: Colors.white70, fontSize: 12, height: 1.35),
          ),
          Text(
            'Little Nate: ${row['little_nate'] ?? ''}',
            style: const TextStyle(color: Colors.white70, fontSize: 12, height: 1.35),
          ),
        ],
      ),
    );
  }

  Widget _image(Map row) {
    final url = row['url']?.toString() ?? '';
    final when = row['at_label']?.toString() ?? '';
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (when.isNotEmpty)
            Text(when, style: const TextStyle(color: Colors.white38, fontSize: 11)),
          if (url.isNotEmpty)
            TheraPanelImage(url: url, height: 96, showZoomHint: true),
          _fact(row['narrative']),
        ],
      ),
    );
  }
}

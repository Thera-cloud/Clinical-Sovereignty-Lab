import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

/// Thera-World panel image: tap to fullscreen pinch-zoom.
class TheraPanelImage extends StatefulWidget {
  final String url;
  final double height;
  final BorderRadius borderRadius;
  final bool showZoomHint;
  final String semanticLabel;
  final VoidCallback? onZoomOpened;
  final VoidCallback? onZoomClosed;

  const TheraPanelImage({
    super.key,
    required this.url,
    this.height = 300,
    this.borderRadius = const BorderRadius.all(Radius.circular(12)),
    this.showZoomHint = true,
    this.semanticLabel = 'Theraworld image',
    this.onZoomOpened,
    this.onZoomClosed,
  });

  /// Fullscreen zoom on the root navigator so a vault sheet cannot trap the
  /// route, and so the chat ListView can restore scroll when this Future
  /// completes.
  static Future<void> openZoom(BuildContext context, String url) async {
    if (url.isEmpty) return;
    FocusManager.instance.primaryFocus?.unfocus();
    await Navigator.of(context, rootNavigator: true).push(
      PageRouteBuilder(
        opaque: true,
        barrierColor: Colors.black,
        pageBuilder: (_, __, ___) => TheraPanelZoomPage(url: url),
        transitionsBuilder: (_, anim, __, child) =>
            FadeTransition(opacity: anim, child: child),
      ),
    );
  }

  @override
  State<TheraPanelImage> createState() => _TheraPanelImageState();
}

class _TheraPanelImageState extends State<TheraPanelImage> {
  Uint8List? _bytes;
  bool _fetchDone = false;

  @override
  void initState() {
    super.initState();
    _loadBytes();
  }

  @override
  void didUpdateWidget(covariant TheraPanelImage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.url != widget.url) {
      _bytes = null;
      _fetchDone = false;
      _loadBytes();
    }
  }

  Future<void> _loadBytes() async {
    final url = widget.url.trim();
    if (url.isEmpty) {
      if (mounted) setState(() => _fetchDone = true);
      return;
    }
    try {
      final resp = await http.get(Uri.parse(url));
      if (!mounted || widget.url.trim() != url) return;
      if (resp.statusCode == 200 && resp.bodyBytes.isNotEmpty) {
        setState(() {
          _bytes = resp.bodyBytes;
          _fetchDone = true;
        });
        return;
      }
    } catch (_) {}
    if (mounted && widget.url.trim() == url) {
      setState(() => _fetchDone = true);
    }
  }

  Widget _broken() {
    return Container(
      height: widget.height,
      color: Colors.black,
      alignment: Alignment.center,
      child: const Icon(Icons.broken_image_outlined,
          color: Color(0xFF8B7355), size: 40),
    );
  }

  Widget _painted() {
    if (_bytes != null && _bytes!.isNotEmpty) {
      return Image.memory(
        _bytes!,
        fit: BoxFit.cover,
        height: widget.height,
        width: double.infinity,
        gaplessPlayback: true,
        errorBuilder: (_, __, ___) => _broken(),
      );
    }
    if (!_fetchDone) {
      return Container(
        height: widget.height,
        color: Colors.black,
        alignment: Alignment.center,
        child: const SizedBox(
          width: 22,
          height: 22,
          child: CircularProgressIndicator(
            strokeWidth: 2,
            color: Color(0xFFE8D5A3),
          ),
        ),
      );
    }
    return Image.network(
      widget.url,
      fit: BoxFit.cover,
      height: widget.height,
      width: double.infinity,
      // Web byte-fetch fails closed on these stills. The image tag
      // still paints them, so use that when the byte fetch fails.
      webHtmlElementStrategy: WebHtmlElementStrategy.fallback,
      errorBuilder: (_, __, ___) => _broken(),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (widget.url.isEmpty) return const SizedBox.shrink();
    return Semantics(
      label: widget.semanticLabel,
      button: true,
      image: true,
      child: SelectionContainer.disabled(
        child: GestureDetector(
          onTap: () async {
            widget.onZoomOpened?.call();
            await TheraPanelImage.openZoom(context, widget.url);
            widget.onZoomClosed?.call();
          },
          child: Stack(
            alignment: Alignment.bottomRight,
            children: [
              ClipRRect(
                borderRadius: widget.borderRadius,
                child: ColoredBox(
                  color: Colors.black,
                  child: IgnorePointer(child: _painted()),
                ),
              ),
              if (widget.showZoomHint)
                Padding(
                  padding: const EdgeInsets.all(8),
                  child: Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                    decoration: BoxDecoration(
                      color: Colors.black.withValues(alpha: 0.55),
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: const Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(Icons.zoom_in, color: Color(0xFFE8D5A3), size: 14),
                        SizedBox(width: 4),
                        Text('Tap to zoom',
                            style: TextStyle(
                                color: Color(0xFFE8D5A3), fontSize: 11)),
                      ],
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class TheraPanelZoomPage extends StatefulWidget {
  final String url;
  const TheraPanelZoomPage({super.key, required this.url});

  @override
  State<TheraPanelZoomPage> createState() => _TheraPanelZoomPageState();
}

class _TheraPanelZoomPageState extends State<TheraPanelZoomPage> {
  Uint8List? _bytes;
  bool _fetchDone = false;

  @override
  void initState() {
    super.initState();
    _loadBytes();
  }

  Future<void> _loadBytes() async {
    final url = widget.url.trim();
    if (url.isEmpty) {
      if (mounted) setState(() => _fetchDone = true);
      return;
    }
    try {
      final resp = await http.get(Uri.parse(url));
      if (!mounted) return;
      if (resp.statusCode == 200 && resp.bodyBytes.isNotEmpty) {
        setState(() {
          _bytes = resp.bodyBytes;
          _fetchDone = true;
        });
        return;
      }
    } catch (_) {}
    if (mounted) setState(() => _fetchDone = true);
  }

  Widget _painted() {
    if (_bytes != null && _bytes!.isNotEmpty) {
      return Image.memory(
        _bytes!,
        fit: BoxFit.contain,
        gaplessPlayback: true,
        errorBuilder: (_, __, ___) => const Icon(
            Icons.broken_image_outlined,
            color: Color(0xFF8B7355),
            size: 64),
      );
    }
    if (!_fetchDone) {
      return const CircularProgressIndicator(color: Color(0xFFE8D5A3));
    }
    return Image.network(
      widget.url,
      fit: BoxFit.contain,
      webHtmlElementStrategy: WebHtmlElementStrategy.fallback,
      errorBuilder: (_, __, ___) => const Icon(
          Icons.broken_image_outlined,
          color: Color(0xFF8B7355),
          size: 64),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      body: SelectionContainer.disabled(
        child: Stack(
          children: [
            Center(
              child: Semantics(
                label: 'Theraworld image, zoomed',
                image: true,
                child: InteractiveViewer(
                  minScale: 0.8,
                  maxScale: 5,
                  panEnabled: true,
                  scaleEnabled: true,
                  child: _painted(),
                ),
              ),
            ),
            SafeArea(
              child: Align(
                alignment: Alignment.topRight,
                child: IconButton(
                  icon: const Icon(Icons.close, color: Colors.white, size: 28),
                  tooltip: 'Close Theraworld image',
                  onPressed: () => Navigator.pop(context),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

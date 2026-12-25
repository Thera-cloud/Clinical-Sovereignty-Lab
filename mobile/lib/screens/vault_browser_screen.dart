// =============================================================================
// SOVEREIGN VAULT BROWSER — B8
// Folder tree, grid/list toggle, search, pull-to-refresh, storage stats
// =============================================================================

import 'package:flutter/material.dart';
import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:http/http.dart' as http;
import 'package:file_picker/file_picker.dart';
import 'dart:convert';
import 'dart:typed_data';
import '../io_file_stub.dart' if (dart.library.io) 'dart:io' show File;
import '../config/app_config.dart';
import '../widgets/vault_preview_window.dart';
import '../widgets/thera_panel_image.dart';
import '../widgets/thera_go_deeper_ask.dart';
import '../widgets/thera_panel_legend.dart';
import '../widgets/thera_region_choice.dart';
import 'package:url_launcher/url_launcher.dart';
import '../services/web_download.dart';
import 'nate_organizer_screen.dart';

// Design tokens
class _VaultDesign {
  static const bgVoid = Color(0xFF050505);
  static const bgChamber = Color(0xFF0A0A0A);
  static const bgElevated = Color(0xFF111111);
  static const gold = Color(0xFFC9A962);
  static const goldBright = Color(0xFFE8D5A3);
  static const goldDim = Color(0xFF8B7355);
  static const cyan = Color(0xFF4ECDC4);
  static const purple = Color(0xFF9D4EDD);
  static const red = Color(0xFFEF4444);
  static const textPrimary = Color(0xFFFFFFFF);
  static const textSecondary = Color(0xFF888888);
  static const border = Color(0xFF252525);
}

const _kKnownSseDeliveryTypes = {
  'weekly_clip',
  'weekly_recap',
  'monthly_recap',
  'monthly_clip',
  'daily_panel',
};

/// True when grid/list should show a video play tile instead of [Image.network] on the URL.
bool _vaultThumbnailIsVideo(String? thumbUrl, Map<String, dynamic> item) {
  if (thumbUrl != null && thumbUrl.isNotEmpty) {
    final urlPath = thumbUrl.split('?').first.toLowerCase();
    if (urlPath.endsWith('.mp4') || urlPath.endsWith('.webm') || urlPath.endsWith('.mov')) {
      return true;
    }
  }
  final raw = item['_sse'];
  if (raw is Map) {
    final pt = (raw['panel_tone'] ?? '').toString().toLowerCase();
    final py = (raw['panel_type'] ?? '').toString().toLowerCase();
    if (pt.contains('clip') || pt.contains('recap') || pt.contains('weekly') || pt.contains('monthly')) {
      return true;
    }
    if (py.contains('clip') || py.contains('recap')) return true;
  }
  return false;
}

class VaultBrowserScreen extends StatefulWidget {
  final Map<String, dynamic> profile;
  /// When true, tapping an item returns its text content to the caller via
  /// Navigator.pop(context, String) instead of opening the preview modal.
  /// Used by Nate Organizer's "Load from Vault" entry point.
  final bool selectMode;

  const VaultBrowserScreen({super.key, required this.profile, this.selectMode = false});

  @override
  State<VaultBrowserScreen> createState() => _VaultBrowserScreenState();
}

class _VaultBrowserScreenState extends State<VaultBrowserScreen> {
  String get _userId => (widget.profile['hardware_id'] ?? widget.profile['id'] ?? '').toString();
  String get _token => (widget.profile['token'] ?? '').toString();
  String get _baseUrl =>
      AppConfig.apiBaseUrl.replaceAll(RegExp(r'/api/?$'), '').replaceAll(RegExp(r'/+$'), '');
  Map<String, String> get _authHeaders => {
    'X-User-Id': _userId,
    'Content-Type': 'application/json',
    if (_token.isNotEmpty) 'Authorization': 'Bearer $_token',
  };

  List<Map<String, dynamic>> _folders = [];
  List<Map<String, dynamic>> _items = [];
  String? _selectedFolderId;
  bool _isGrid = false;
  bool _starredOnly = false;
  String _searchQuery = '';
  final _searchController = TextEditingController();
  bool _loading = true;
  String? _error;
  int _sseOffset = 0;
  bool _sseHasMore = false;
  int _folderPage = 1;
  int _folderPages = 1;
  bool _loadingMore = false;
  Map<String, dynamic> _sseArchetype = {};
  int _searchOffset = 0;
  bool _searchHasMore = false;

  Map<String, dynamic>? _stats;

  static const int _pageSize = 50;

  bool get _canLoadMore {
    if (_searchQuery.trim().isNotEmpty) return _searchHasMore;
    if (_isSovereignJourneySelected) return _sseHasMore;
    return _folderPage < _folderPages;
  }

  @override
  void initState() {
    super.initState();
    _loadData();
  }

  @override
  void dispose() {
    _searchController.dispose();
    super.dispose();
  }

  Future<void> _loadData() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      if (_searchQuery.trim().isNotEmpty) {
        await _searchItems();
      } else {
        await _loadFolders();
        await Future.wait([_loadItems(), _loadStats()]);
      }
    } catch (e) {
      setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _loadFolders() async {
    final uri = Uri.parse('$_baseUrl/api/v1/vault/folders').replace(
      queryParameters: {'user_id': _userId},
    );
    final resp = await http.get(
      uri,
      headers: _authHeaders,
    ).timeout(const Duration(seconds: 10));
    if (resp.statusCode >= 200 && resp.statusCode < 300) {
      final data = jsonDecode(resp.body);
      final list = data is List ? data : (data['folders'] as List? ?? []);
      setState(() {
        _folders = list.map((e) => Map<String, dynamic>.from(e as Map)).toList();
        // Ensure "Sovereign Journey" tab always exists (virtual — backed by SSE panels, not vault_folders)
        final sjIdx = _folders.indexWhere((f) => f['name'] == 'Sovereign Journey');
        if (sjIdx < 0) {
          _folders.insert(0, <String, dynamic>{'id': '__sse_journey__', 'name': 'Sovereign Journey', 'icon': '🌿', 'item_count': 0, 'is_system': true});
        } else if (sjIdx > 0) {
          _folders.insert(0, _folders.removeAt(sjIdx));
        }
        if (_folders.isNotEmpty && _selectedFolderId == null) {
          _selectedFolderId = _folders.first['id']?.toString();
        }
      });
    } else {
      throw Exception('Failed to load folders: ${resp.statusCode}');
    }
  }

  bool get _isSovereignJourneySelected {
    if (_selectedFolderId == null) return false;
    return _folders.any((f) => f['id']?.toString() == _selectedFolderId && f['name'] == 'Sovereign Journey');
  }

  String? _httpThumb(Map<String, dynamic> item) {
    for (final key in ['thumbnail_url', 'thumbnail_path', 'blob_url', 'blob_path', 'r2_url']) {
      final v = item[key]?.toString() ?? '';
      if (v.startsWith('http://') || v.startsWith('https://')) return v;
    }
    return null;
  }

  Map<String, dynamic> _normalizeVaultItem(Map<String, dynamic> raw) {
    final m = Map<String, dynamic>.from(raw);
    final thumb = _httpThumb(m);
    if (thumb != null) m['thumbnail_url'] = thumb;
    return m;
  }

  Future<void> _loadItems({bool append = false}) async {
    final folderId = _selectedFolderId ?? _folders.firstOrNull?['id']?.toString();
    if (folderId == null) {
      setState(() => _items = []);
      return;
    }
    if (_isSovereignJourneySelected) {
      await _loadSSEPanels(append: append);
      return;
    }
    final page = append ? _folderPage + 1 : 1;
    final uri = Uri.parse('$_baseUrl/api/v1/vault/folders/$folderId/items').replace(
      queryParameters: {
        'user_id': _userId,
        'page': '$page',
        'per_page': '$_pageSize',
        'sort': 'date_desc',
      },
    );
    final resp = await http.get(
      uri,
      headers: _authHeaders,
    ).timeout(const Duration(seconds: 10));
    if (resp.statusCode >= 200 && resp.statusCode < 300) {
      final data = jsonDecode(resp.body);
      List items = data is List ? data : (data['items'] as List? ?? []);
      if (_starredOnly) {
        items = items.where((e) => e['starred'] == true).toList();
      }
      final mapped = items.map((e) => _normalizeVaultItem(Map<String, dynamic>.from(e as Map))).toList();
      final pages = data is Map ? (data['pages'] as num?)?.toInt() ?? 1 : 1;
      setState(() {
        _folderPage = page;
        _folderPages = pages < 1 ? 1 : pages;
        if (append) {
          final seen = _items.map((e) => e['id']?.toString()).toSet();
          _items = [..._items, ...mapped.where((e) => !seen.contains(e['id']?.toString()))];
        } else {
          _items = mapped;
        }
      });
    } else {
      throw Exception('Failed to load items: ${resp.statusCode}');
    }
  }

  Future<void> _loadMore() async {
    if (_loadingMore || !_canLoadMore) return;
    setState(() => _loadingMore = true);
    try {
      if (_searchQuery.trim().isNotEmpty) {
        await _searchItems(append: true);
      } else {
        await _loadItems(append: true);
      }
    } catch (_) {
    } finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  Future<void> _reloadJourneyStill() async {
    if (!mounted) return;
    if (_isSovereignJourneySelected) {
      await _loadSSEPanels();
    }
  }

  Map<String, dynamic> _mapSsePanel(Map<String, dynamic> m, Map archetype) {
    final panelTone = (m['panel_tone'] ?? '').toString();
    final panelType = (m['panel_type'] ?? 'panel').toString();
    final realType =
        panelTone.isNotEmpty && _kKnownSseDeliveryTypes.contains(panelTone) ? panelTone : panelType;
    final region = (m['region'] ?? '').toString();
    final regionPrefix = region == 'neuro' ? 'neuro · ' : '';
    return {
      'id': m['id'] ?? m['panel_id'] ?? '',
      'display_name': '$regionPrefix${realType.replaceAll('_', ' ')} — ${_fmtDate(m['generated_at'])}',
      'content_type': 'sse_panel',
      'created_at': m['generated_at'],
      'thumbnail_url': m['r2_url'],
      'starred': false,
      '_sse': m,
      '_archetype': archetype,
    };
  }

  Map<String, dynamic>? _archetypeCard(Map archetype) {
    if (archetype['archetype_image_url'] == null) return null;
    return {
      'id': 'archetype',
      'display_name': '${archetype['archetype_hint'] ?? 'Your Archetype'}',
      'content_type': 'sse_archetype',
      'thumbnail_url': archetype['archetype_image_url'],
      'starred': false,
      '_sse': {'r2_url': archetype['archetype_image_url'], 'narrative_text': 'This is you in the Thera-World.'},
    };
  }

  void _sortSseItems(List<Map<String, dynamic>> mapped) {
    // Order: today's stills first (journey before storyboard on the same
    // day), then newest first, archetype card last. A stale journey still
    // must never outrank today's daily panel.
    final nowUtc = DateTime.now().toUtc();
    DateTime? when(Map<String, dynamic> it) =>
        DateTime.tryParse((it['created_at'] ?? '').toString())?.toUtc();
    bool isToday(DateTime? d) =>
        d != null &&
        d.year == nowUtc.year &&
        d.month == nowUtc.month &&
        d.day == nowUtc.day;
    mapped.sort((a, b) {
      final aType = a['content_type']?.toString() ?? '';
      final bType = b['content_type']?.toString() ?? '';
      if (aType == 'sse_archetype' && bType != 'sse_archetype') return 1;
      if (bType == 'sse_archetype' && aType != 'sse_archetype') return -1;
      final aD = when(a), bD = when(b);
      final aT = isToday(aD) ? 0 : 1, bT = isToday(bD) ? 0 : 1;
      if (aT != bT) return aT.compareTo(bT);
      if (aD != null && bD != null && aD != bD) return bD.compareTo(aD);
      if (aD == null && bD != null) return 1;
      if (bD == null && aD != null) return -1;
      final aJourney = (a['_sse'] is Map &&
              ((a['_sse']['panel_type'] ?? '') == 'journey'))
          ? 0
          : 1;
      final bJourney = (b['_sse'] is Map &&
              ((b['_sse']['panel_type'] ?? '') == 'journey'))
          ? 0
          : 1;
      return aJourney.compareTo(bJourney);
    });
  }

  Future<void> _loadSSEPanels({bool append = false}) async {
    try {
      final offset = append ? _sseOffset : 0;
      final uri = Uri.parse('$_baseUrl/api/sse-client/journey/panels').replace(
        queryParameters: {
          'limit': '$_pageSize',
          'offset': '$offset',
        },
      );
      final resp = await http.get(uri, headers: _authHeaders).timeout(const Duration(seconds: 10));
      if (resp.statusCode >= 200 && resp.statusCode < 300) {
        final data = jsonDecode(resp.body);
        final panels = data['panels'] as List? ?? [];
        final archetype = Map<String, dynamic>.from((data['archetype'] as Map?) ?? _sseArchetype);
        final mapped = panels.map<Map<String, dynamic>>((p) {
          return _mapSsePanel(Map<String, dynamic>.from(p as Map), archetype);
        }).toList();
        final hasMore = data['has_more'] == true || panels.length >= _pageSize;
        setState(() {
          _sseArchetype = archetype;
          _sseHasMore = hasMore && panels.isNotEmpty;
          if (append) {
            final existing = _items.where((e) => e['content_type'] != 'sse_archetype').toList();
            final seen = existing.map((e) => e['id']?.toString()).toSet();
            final fresh = mapped.where((e) => !seen.contains(e['id']?.toString())).toList();
            existing.addAll(fresh);
            final card = _archetypeCard(archetype);
            if (card != null) existing.add(card);
            _items = existing;
            _sseOffset = offset + panels.length;
            if (panels.isEmpty || fresh.isEmpty) _sseHasMore = false;
          } else {
            _sortSseItems(mapped);
            final card = _archetypeCard(archetype);
            if (card != null) mapped.add(card);
            _items = mapped;
            _sseOffset = panels.length;
          }
        });
      }
    } catch (e) {
      if (!append) setState(() => _items = []);
    }
  }

  String _fmtDate(dynamic d) {
    if (d == null) return '';
    final s = d.toString();
    return s.length >= 10 ? s.substring(0, 10) : s;
  }

  String _sseAskNateMessage(Map<String, dynamic> item) {
    final sse = item['_sse'] as Map<String, dynamic>? ?? {};
    final imgUrl = sse['r2_url']?.toString() ??
        item['thumbnail_url']?.toString() ??
        '';
    return theraGoDeeperAsk(
      panelId: item['id']?.toString() ?? '',
      imageUrl: imgUrl,
      narrative: sse['narrative_text']?.toString() ?? '',
      character: sse['character_manifest']?.toString() ?? '',
      biome: sse['biome']?.toString() ?? '',
    );
  }

  Future<void> _searchItems({bool append = false}) async {
    if (_searchQuery.trim().isEmpty) return;
    final offset = append ? _searchOffset : 0;
    final uri = Uri.parse('$_baseUrl/api/v1/vault/search').replace(
      queryParameters: {
        'user_id': _userId,
        'q': _searchQuery.trim(),
        'max_results': '$_pageSize',
        'offset': '$offset',
      },
    );
    final resp = await http.get(
      uri,
      headers: _authHeaders,
    ).timeout(const Duration(seconds: 10));
    if (resp.statusCode >= 200 && resp.statusCode < 300) {
      final data = jsonDecode(resp.body);
      List items = data is List ? data : (data['results'] as List? ?? data['items'] as List? ?? []);
      if (_starredOnly) {
        items = items.where((e) => e['starred'] == true).toList();
      }
      final mapped = items.map((e) => _normalizeVaultItem(Map<String, dynamic>.from(e as Map))).toList();
      setState(() {
        if (append) {
          final seen = _items.map((e) => e['id']?.toString()).toSet();
          final fresh = mapped.where((e) => !seen.contains(e['id']?.toString())).toList();
          _items = [..._items, ...fresh];
          _searchOffset = offset + mapped.length;
          _searchHasMore = mapped.length >= _pageSize && fresh.isNotEmpty;
        } else {
          _items = mapped;
          _searchOffset = mapped.length;
          _searchHasMore = mapped.length >= _pageSize;
        }
      });
    } else {
      throw Exception('Search failed: ${resp.statusCode}');
    }
  }

  Future<void> _loadStats() async {
    final uri = Uri.parse('$_baseUrl/api/v1/vault/stats').replace(
      queryParameters: {'user_id': _userId},
    );
    final resp = await http.get(
      uri,
      headers: _authHeaders,
    ).timeout(const Duration(seconds: 5));
    if (resp.statusCode >= 200 && resp.statusCode < 300) {
      setState(() => _stats = Map<String, dynamic>.from(jsonDecode(resp.body) as Map));
    }
  }

  String _formatBytes(int bytes) {
    if (bytes < 1024) return '$bytes B';
    if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
    return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} GB';
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: _VaultDesign.bgVoid,
      appBar: AppBar(
        backgroundColor: _VaultDesign.bgChamber,
        elevation: 0,
        title: const Text(
          'Sovereign Vault',
          style: TextStyle(
            color: _VaultDesign.textPrimary,
            fontFamily: 'Courier',
            fontSize: 18,
          ),
        ),
        leading: IconButton(
          icon: const Icon(Icons.arrow_back, color: _VaultDesign.gold),
          onPressed: () => Navigator.pop(context),
        ),
        actions: [
          IconButton(
            icon: Icon(
              _isGrid ? Icons.view_list : Icons.grid_view,
              color: _VaultDesign.gold,
            ),
            onPressed: () => setState(() => _isGrid = !_isGrid),
          ),
          IconButton(
            icon: Icon(
              _starredOnly ? Icons.star : Icons.star_border,
              color: _starredOnly ? _VaultDesign.gold : _VaultDesign.textSecondary,
            ),
            onPressed: () => setState(() {
              _starredOnly = !_starredOnly;
              _loadData();
            }),
          ),
        ],
      ),
      body: Column(
        children: [
          // Search bar
          Container(
            padding: const EdgeInsets.all(12),
            color: _VaultDesign.bgChamber,
            child: TextField(
              controller: _searchController,
              onSubmitted: (v) => setState(() {
                _searchQuery = v;
                _loadData();
              }),
              onChanged: (v) => setState(() => _searchQuery = v),
              style: const TextStyle(color: _VaultDesign.textPrimary),
              decoration: InputDecoration(
                hintText: 'Search vault...',
                hintStyle: const TextStyle(color: _VaultDesign.textSecondary),
                prefixIcon: const Icon(Icons.search, color: _VaultDesign.gold, size: 20),
                filled: true,
                fillColor: _VaultDesign.bgElevated,
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(8),
                  borderSide: const BorderSide(color: _VaultDesign.border),
                ),
              ),
            ),
          ),
          // Folder tabs (top tabs for mobile)
          if (_folders.isNotEmpty && _searchQuery.trim().isEmpty)
            SizedBox(
              height: 44,
              child: ListView(
                scrollDirection: Axis.horizontal,
                padding: const EdgeInsets.symmetric(horizontal: 12),
                children: _folders.map((f) {
                  final id = f['id']?.toString();
                  final selected = id == _selectedFolderId;
                  final isSJ = f['name'] == 'Sovereign Journey';
                  final accent = isSJ ? const Color(0xFF00E5A0) : _VaultDesign.gold;
                  return Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: ChoiceChip(
                      avatar: isSJ ? Text(f['icon'] ?? '🌿', style: const TextStyle(fontSize: 14)) : null,
                      label: Text(f['name'] ?? '?', style: const TextStyle(fontSize: 12)),
                      selected: selected,
                      onSelected: (v) {
                        setState(() {
                          _selectedFolderId = id;
                          _sseOffset = 0;
                          _sseHasMore = false;
                          _folderPage = 1;
                          _folderPages = 1;
                        });
                        _loadItems();
                      },
                      backgroundColor: _VaultDesign.bgElevated,
                      selectedColor: accent.withOpacity(0.3),
                      labelStyle: TextStyle(
                        color: selected ? accent : _VaultDesign.textSecondary,
                      ),
                    ),
                  );
                }).toList(),
              ),
            ),
          const SizedBox(height: 8),
          // Content area
          Expanded(
            child: RefreshIndicator(
              onRefresh: _loadData,
              color: _VaultDesign.gold,
              backgroundColor: _VaultDesign.bgElevated,
              child: _buildContent(),
            ),
          ),
          // Stats bar
          _buildStatsBar(),
        ],
      ),
      floatingActionButton: FloatingActionButton(
        backgroundColor: _VaultDesign.gold,
        onPressed: () => _showUploadOptions(),
        child: const Icon(Icons.add, color: Colors.black),
      ),
    );
  }

  Widget _buildContent() {
    if (_loading && _items.isEmpty) {
      return const Center(
        child: CircularProgressIndicator(color: _VaultDesign.gold),
      );
    }
    if (_error != null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.error_outline, color: _VaultDesign.red, size: 48),
              const SizedBox(height: 12),
              Text(
                _error!,
                textAlign: TextAlign.center,
                style: const TextStyle(color: _VaultDesign.textSecondary, fontSize: 13),
              ),
              const SizedBox(height: 16),
              TextButton(
                onPressed: _loadData,
                child: const Text('Retry', style: TextStyle(color: _VaultDesign.gold)),
              ),
            ],
          ),
        ),
      );
    }
    if (_items.isEmpty) {
      final sjFolder = _folders.any((f) => f['id']?.toString() == _selectedFolderId && f['name'] == 'Sovereign Journey');
      final emptyMsg = sjFolder
          ? 'Your journey panels will appear here'
          : (_searchQuery.isNotEmpty ? 'No results' : 'No items yet');
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(sjFolder ? Icons.auto_awesome : Icons.folder_open,
              color: sjFolder ? const Color(0xFF00E5A0).withOpacity(0.5) : _VaultDesign.goldDim.withOpacity(0.5), size: 64),
            const SizedBox(height: 12),
            Text(emptyMsg, style: const TextStyle(color: _VaultDesign.textSecondary)),
            if (sjFolder)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 24),
                child: TheraRegionChoice(
                  token: _token,
                  userId: (widget.profile['username'] ?? _userId).toString(),
                  onApplied: _reloadJourneyStill,
                ),
              ),
            if (!sjFolder) ...[
              const SizedBox(height: 8),
              TextButton.icon(
                onPressed: _searchQuery.isNotEmpty ? null : _showUploadOptions,
                icon: const Icon(Icons.upload, color: _VaultDesign.gold, size: 18),
                label: const Text('Upload', style: TextStyle(color: _VaultDesign.gold)),
              ),
            ],
          ],
        ),
      );
    }
    final sjSelected = _folders.any((f) => f['id']?.toString() == _selectedFolderId && f['name'] == 'Sovereign Journey');
    final pushItems = sjSelected ? _items.where((it) {
      final d = it['dimensions'];
      if (d is Map) return d['push_to_photos_requested'] == true;
      return false;
    }).toList() : <Map<String, dynamic>>[];
    return Column(children: [
      if (sjSelected) TheraRegionChoice(
        token: _token,
        userId: (widget.profile['username'] ?? _userId).toString(),
        onApplied: _reloadJourneyStill,
      ),
      if (pushItems.isNotEmpty)
        Container(
          margin: const EdgeInsets.fromLTRB(12, 4, 12, 4),
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          decoration: BoxDecoration(
            color: const Color(0xFF00E5A0).withOpacity(0.12),
            borderRadius: BorderRadius.circular(8),
          ),
          child: Row(children: [
            const Icon(Icons.save_alt, color: Color(0xFF00E5A0), size: 18),
            const SizedBox(width: 8),
            Text('${pushItems.length} panel(s) expiring — save to photos',
              style: const TextStyle(color: Color(0xFF00E5A0), fontSize: 12)),
          ]),
        ),
      Expanded(child: _isGrid ? _buildGrid() : _buildList()),
      if (_canLoadMore)
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
          child: TextButton(
            onPressed: _loadingMore ? null : _loadMore,
            child: Text(
              _loadingMore ? 'Loading…' : 'Load older',
              style: const TextStyle(color: _VaultDesign.gold),
            ),
          ),
        ),
    ]);
  }

  Widget _buildGrid() {
    return GridView.builder(
      padding: const EdgeInsets.all(12),
      gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
        crossAxisCount: 2,
        mainAxisSpacing: 12,
        crossAxisSpacing: 12,
        childAspectRatio: 0.85,
      ),
      itemCount: _items.length,
      itemBuilder: (ctx, i) => _VaultItemCard(
        item: _items[i],
        onTap: () => _openItem(_items[i]),
        onStar: () => _toggleStar(_items[i]),
      ),
    );
  }

  Widget _buildList() {
    return ListView.builder(
      padding: const EdgeInsets.all(12),
      itemCount: _items.length,
      itemBuilder: (ctx, i) => _VaultItemTile(
        item: _items[i],
        onTap: () => _openItem(_items[i]),
        onStar: () => _toggleStar(_items[i]),
      ),
    );
  }

  Widget _buildStatsBar() {
    final totalBytes = _stats?['total_size_bytes'] ?? 0;
    final limitBytes = _stats?['storage_limit_bytes'] ?? _stats?['limit_bytes'] ?? (5 * 1024 * 1024 * 1024); // 5 GB default
    final sizeUnknown = _stats?['size_unknown'] == true;
    final itemCount = _stats?['total_items'] ?? 0;
    final pct = limitBytes > 0 ? (totalBytes / limitBytes).clamp(0.0, 1.0) : 0.0;

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
      decoration: const BoxDecoration(
        color: _VaultDesign.bgChamber,
        border: Border(top: BorderSide(color: _VaultDesign.border)),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text(
                sizeUnknown
                    ? '$itemCount files'
                    : '${_formatBytes(totalBytes)} / ${_formatBytes(limitBytes)}',
                style: const TextStyle(
                  color: _VaultDesign.textSecondary,
                  fontSize: 12,
                  fontFamily: 'Courier',
                ),
              ),
              Text(
                sizeUnknown ? '' : '${(pct * 100).toInt()}%',
                style: const TextStyle(
                  color: _VaultDesign.gold,
                  fontSize: 12,
                  fontFamily: 'Courier',
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: LinearProgressIndicator(
              value: pct,
              minHeight: 6,
              backgroundColor: _VaultDesign.bgElevated,
              valueColor: AlwaysStoppedAnimation<Color>(
                pct > 0.9 ? _VaultDesign.red : _VaultDesign.gold,
              ),
            ),
          ),
        ],
      ),
    );
  }

  void _showUploadOptions() {
    showModalBottomSheet(
      context: context,
      backgroundColor: _VaultDesign.bgChamber,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(16)),
      ),
      builder: (ctx) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'Add to Vault',
                style: TextStyle(
                  color: _VaultDesign.gold,
                  fontSize: 18,
                  fontWeight: FontWeight.bold,
                ),
              ),
              const SizedBox(height: 16),
              ListTile(
                leading: const Icon(Icons.upload_file, color: _VaultDesign.gold),
                title: const Text('Upload File', style: TextStyle(color: _VaultDesign.textPrimary)),
                onTap: () {
                  Navigator.pop(ctx);
                  _pickAndUpload();
                },
              ),
              ListTile(
                leading: const Icon(Icons.transfer_within_a_station, color: _VaultDesign.purple),
                title: const Text('Transfer Crystal', style: TextStyle(color: _VaultDesign.textPrimary)),
                onTap: () {
                  Navigator.pop(ctx);
                  _showTransferCrystalFlow();
                },
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _pickAndUpload() async {
    try {
      final result = await FilePicker.platform.pickFiles(allowMultiple: false);
      if (result == null || result.files.isEmpty) return;
      final file = result.files.single;
      Uint8List? bytes = file.bytes;
      if (bytes == null && file.path != null && !kIsWeb) {
        bytes = await _readFileBytes(file.path!);
      }
      if (bytes == null) return;
      final uri = Uri.parse('$_baseUrl/api/v1/upload');
      final request = http.MultipartRequest('POST', uri);
      request.headers['X-User-Id'] = _userId;
      if (_token.isNotEmpty) request.headers['Authorization'] = 'Bearer $_token';
      request.files.add(http.MultipartFile.fromBytes(
        'file',
        bytes,
        filename: file.name,
      ));
      final streamed = await request.send().timeout(const Duration(seconds: 60));
      final resp = await http.Response.fromStream(streamed);
      if (resp.statusCode >= 200 && resp.statusCode < 300) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Upload complete'), backgroundColor: _VaultDesign.gold),
          );
          _loadData();
        }
      } else {
        throw Exception('Upload failed: ${resp.statusCode}');
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Upload failed: $e'), backgroundColor: _VaultDesign.red),
        );
      }
    }
  }

  Future<Uint8List> _readFileBytes(String path) async {
    return Uint8List.fromList(await File(path).readAsBytes());
  }

  // ─── Transfer Crystal Flow ───
  void _showTransferCrystalFlow() {
    showModalBottomSheet(
      context: context,
      backgroundColor: _VaultDesign.bgElevated,
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(16))),
      builder: (ctx) => Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text('Transfer Crystal', style: TextStyle(color: _VaultDesign.gold, fontSize: 18, fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            const Text('Import your AI chat history from another platform.', style: TextStyle(color: _VaultDesign.textSecondary, fontSize: 12)),
            const SizedBox(height: 16),
            _crystalSourceTile(ctx, 'ChatGPT (OpenAI)', 'ZIP export', Icons.chat_bubble, 'chatgpt'),
            _crystalSourceTile(ctx, 'Claude (Anthropic)', 'JSON export', Icons.psychology, 'claude'),
            _crystalSourceTile(ctx, 'Gemini (Google)', 'Takeout export', Icons.auto_awesome, 'gemini'),
            _crystalSourceTile(ctx, 'Replika', 'JSON or CSV', Icons.favorite, 'replika'),
            const SizedBox(height: 8),
            ListTile(
              leading: const Icon(Icons.auto_fix_high, color: _VaultDesign.gold),
              title: const Text('Auto-Detect', style: TextStyle(color: _VaultDesign.textPrimary)),
              onTap: () { Navigator.pop(ctx); _pickAndUploadCrystal('auto'); },
            ),
          ],
        ),
      ),
    );
  }

  Widget _crystalSourceTile(BuildContext ctx, String title, String sub, IconData icon, String src) {
    return ListTile(
      leading: Icon(icon, color: _VaultDesign.gold),
      title: Text(title, style: const TextStyle(color: _VaultDesign.textPrimary)),
      subtitle: Text(sub, style: const TextStyle(color: _VaultDesign.textSecondary, fontSize: 11)),
      onTap: () { Navigator.pop(ctx); _pickAndUploadCrystal(src); },
    );
  }

  Future<void> _pickAndUploadCrystal(String source) async {
    try {
      final result = await FilePicker.platform.pickFiles(
        allowMultiple: false,
        type: FileType.custom,
        allowedExtensions: ['zip', 'json', 'csv'],
      );
      if (result == null || result.files.isEmpty) return;
      final file = result.files.single;
      Uint8List? bytes = file.bytes;
      if (bytes == null && file.path != null && !kIsWeb) {
        bytes = await _readFileBytes(file.path!);
      }
      if (bytes == null) return;

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Importing... this may take a moment'), backgroundColor: _VaultDesign.gold),
        );
      }

      final uri = Uri.parse('$_baseUrl/api/v1/vault/import');
      final request = http.MultipartRequest('POST', uri);
      request.headers['X-User-Id'] = _userId;
      if (_token.isNotEmpty) request.headers['Authorization'] = 'Bearer $_token';
      request.fields['source'] = source;
      request.files.add(http.MultipartFile.fromBytes('file', bytes, filename: file.name));
      final streamed = await request.send().timeout(const Duration(seconds: 120));
      final resp = await http.Response.fromStream(streamed);

      if (!mounted) return;
      if (resp.statusCode >= 200 && resp.statusCode < 300) {
        final data = jsonDecode(resp.body);
        final crystal = data['crystal'];
        final stats = data['stats'];
        showDialog(
          context: context,
          builder: (ctx) => AlertDialog(
            backgroundColor: _VaultDesign.bgElevated,
            title: const Text('Transfer Crystal Created', style: TextStyle(color: _VaultDesign.gold)),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (stats != null) ...[
                  Text('Source: ${data['source'] ?? source}', style: const TextStyle(color: _VaultDesign.textSecondary, fontSize: 12)),
                  if (stats['conversations_imported'] != null)
                    Text('Conversations: ${stats['conversations_imported']}', style: const TextStyle(color: _VaultDesign.textSecondary, fontSize: 12)),
                  const SizedBox(height: 8),
                ],
                if (crystal != null && crystal is Map)
                  Text(crystal['summary'] ?? 'Crystal created successfully', style: const TextStyle(color: _VaultDesign.textPrimary, fontSize: 12))
                else
                  const Text('Imported into Sovereign Vault.', style: TextStyle(color: _VaultDesign.textPrimary, fontSize: 12)),
              ],
            ),
            actions: [TextButton(onPressed: () { Navigator.pop(ctx); _loadData(); }, child: const Text('Done', style: TextStyle(color: _VaultDesign.gold)))],
          ),
        );
      } else {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Import failed: ${resp.statusCode}'), backgroundColor: _VaultDesign.gold),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Error: $e'), backgroundColor: _VaultDesign.gold),
        );
      }
    }
  }

  bool get _isSovereignCircle {
    final plan = (widget.profile['subscription_plan'] ?? '').toString().toUpperCase();
    return plan == 'SOVEREIGN_CIRCLE' || plan == 'TOP_TIER' || plan == 'TOP';
  }

  void _openItem(Map<String, dynamic> item) {
    final isSSE = item['content_type'] == 'sse_panel' || item['content_type'] == 'sse_archetype';
    if (widget.selectMode) {
      _returnItemForSelection(item);
      return;
    }
    if (isSSE) {
      _openSSEPanel(item);
      return;
    }
    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (ctx) => VaultPreviewWindow(
        item: item,
        onOpenInVault: () => Navigator.pop(ctx),
        onAskNate: () {
          Navigator.pop(ctx);
          Navigator.pop(context, item['id']?.toString());
        },
        onStar: () {
          _toggleStar(item);
          Navigator.pop(ctx);
        },
        extraActions: _isSovereignCircle ? [
          VaultExtraAction(
            icon: Icons.auto_fix_high,
            label: 'Organize with Nate',
            color: _VaultDesign.gold,
            onTap: () {
              Navigator.pop(ctx);
              Navigator.push(context, MaterialPageRoute(
                builder: (_) => NateOrganizerScreen(
                  profile: widget.profile,
                  vaultItemId: item['id']?.toString(),
                  initialContent: item['extracted_text_preview']?.toString(),
                ),
              ));
            },
          ),
        ] : null,
      ),
    );
  }

  Future<void> _returnItemForSelection(Map<String, dynamic> item) async {
    final isSSE = item['content_type'] == 'sse_panel' || item['content_type'] == 'sse_archetype';
    if (isSSE) {
      final msg = _sseAskNateMessage(item);
      if (mounted) Navigator.pop(context, msg.trim());
      return;
    }
    var preview = item['extracted_text_preview']?.toString() ?? '';
    final itemId = item['id']?.toString() ?? '';
    if (itemId.isNotEmpty) {
      try {
        final resp = await http.get(
          Uri.parse('$_baseUrl/api/v1/vault/items/$itemId'),
          headers: _authHeaders,
        ).timeout(const Duration(seconds: 8));
        if (resp.statusCode >= 200 && resp.statusCode < 300) {
          final data = jsonDecode(resp.body) as Map<String, dynamic>;
          final fullText = data['extracted_text']?.toString()
              ?? data['extracted_text_preview']?.toString()
              ?? '';
          if (fullText.trim().isNotEmpty) preview = fullText;
        }
      } catch (_) {}
    }
    if (!mounted) return;
    if (preview.trim().isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('No text content available for this item.'),
        backgroundColor: _VaultDesign.red,
      ));
      return;
    }
    Navigator.pop(context, preview);
  }

  void _openSSEPanel(Map<String, dynamic> item) {
    final sse = item['_sse'] as Map<String, dynamic>? ?? {};
    final imgUrl = sse['r2_url']?.toString() ??
        item['thumbnail_url']?.toString() ??
        item['blob_url']?.toString() ??
        '';
    final narrative = sse['narrative_text']?.toString() ?? '';
    final biome = sse['biome']?.toString() ?? '';
    final tone = sse['panel_tone']?.toString() ?? '';
    final panelId = item['id']?.toString() ?? '';
    final pType = sse['panel_type']?.toString() ?? '';
    final character = sse['character_manifest']?.toString() ?? '';
    // Strip query string before extension check (R2 presigned URLs have ?X-Amz-...)
    final urlPath = imgUrl.split('?').first.toLowerCase();
    final pTone = tone.toLowerCase();
    final pTypeLower = pType.toLowerCase();
    final isVideo = urlPath.endsWith('.mp4') ||
        urlPath.endsWith('.webm') ||
        urlPath.endsWith('.mov') ||
        pTypeLower.contains('clip') ||
        pTypeLower.contains('recap') ||
        pTone.contains('clip') ||
        pTone.contains('recap') ||
        pTone.contains('weekly') ||
        pTone.contains('monthly');
    // Mark as viewed
    if (panelId.isNotEmpty && panelId != 'archetype') {
      http.post(Uri.parse('$_baseUrl/api/sse-client/panel/$panelId/viewed'), headers: _authHeaders);
    }
    showModalBottomSheet(
      context: context,
      useRootNavigator: true,
      isScrollControlled: true,
      backgroundColor: _VaultDesign.bgChamber,
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(16))),
      builder: (ctx) => DraggableScrollableSheet(
        initialChildSize: 0.85, minChildSize: 0.4, maxChildSize: 0.95,
        expand: false,
        builder: (_, scrollCtrl) => ListView(controller: scrollCtrl, padding: const EdgeInsets.all(16), children: [
          if (imgUrl.isNotEmpty && isVideo)
            GestureDetector(
              onTap: () => launchUrl(Uri.parse(imgUrl), mode: LaunchMode.externalApplication),
              child: Container(height: 300, decoration: BoxDecoration(color: Colors.black, borderRadius: BorderRadius.circular(12)),
                child: const Center(child: Icon(Icons.play_circle_fill, color: Color(0xFFC9A962), size: 72))),
            )
          else if (imgUrl.isNotEmpty)
            TheraPanelImage(url: imgUrl, height: 300),
          const SizedBox(height: 16),
          if (narrative.isNotEmpty)
            Text(narrative, style: const TextStyle(color: _VaultDesign.textPrimary, fontSize: 15, height: 1.6)),
          const SizedBox(height: 12),
          if (biome.isNotEmpty || tone.isNotEmpty || character.isNotEmpty)
            Wrap(spacing: 8, children: [
              if (character.isNotEmpty) Chip(label: Text(character, style: const TextStyle(fontSize: 11, color: Color(0xFF9D4EDD))), backgroundColor: const Color(0xFF9D4EDD).withOpacity(0.12)),
              if (biome.isNotEmpty) Chip(label: Text(biome.replaceAll('_', ' '), style: const TextStyle(fontSize: 11, color: Color(0xFF00E5A0))), backgroundColor: const Color(0xFF00E5A0).withOpacity(0.12)),
              if (tone.isNotEmpty) Chip(label: Text(tone, style: const TextStyle(fontSize: 11, color: _VaultDesign.gold)), backgroundColor: _VaultDesign.gold.withOpacity(0.12)),
            ]),
          const SizedBox(height: 16),
          Wrap(spacing: 8, runSpacing: 8, children: [
            if (imgUrl.isNotEmpty) OutlinedButton.icon(
              icon: const Icon(Icons.download, size: 18),
              label: const Text('Download'),
              style: OutlinedButton.styleFrom(foregroundColor: _VaultDesign.gold, side: BorderSide(color: _VaultDesign.gold.withOpacity(0.5))),
              onPressed: () async {
                final ext = isVideo ? 'mp4' : 'png';
                if (kIsWeb) {
                  await downloadUrlToDevice(imgUrl, 'sovereign_journey_${DateTime.now().millisecondsSinceEpoch}.$ext');
                } else {
                  launchUrl(Uri.parse(imgUrl), mode: LaunchMode.externalApplication);
                }
              },
            ),
            if (panelId.isNotEmpty && panelId != 'archetype') OutlinedButton.icon(
              icon: const Icon(Icons.menu_book_outlined, size: 18),
              label: const Text('Legend'),
              style: OutlinedButton.styleFrom(foregroundColor: _VaultDesign.purple, side: BorderSide(color: _VaultDesign.purple.withOpacity(0.5))),
              onPressed: () => _showCodexLegend(panelId, item: item),
            ),
            ElevatedButton.icon(
              icon: const Icon(Icons.forum_outlined, size: 18),
              label: const Text('Go deeper with Nate'),
              style: ElevatedButton.styleFrom(backgroundColor: _VaultDesign.gold, foregroundColor: Colors.black),
              onPressed: () {
                Navigator.pop(ctx);
                Navigator.pop(context, _sseAskNateMessage(item));
              },
            ),
          ]),
        ]),
      ),
    );
  }

  // Thera-World Global Symbol Safety System — Layer C3 (Codex/Legend).
  void _showCodexLegend(String panelId, {Map<String, dynamic>? item}) {
    showTheraPanelLegend(
      context: context,
      apiBase: _baseUrl,
      panelId: panelId,
      authHeaders: _authHeaders,
      onGoDeeper: item == null
          ? null
          : () {
              final msg = _sseAskNateMessage(item);
              final nav = Navigator.of(this.context);
              nav.pop();
              nav.pop(msg);
            },
    );
  }

  Future<void> _toggleStar(Map<String, dynamic> item) async {
    final ct = (item['content_type'] ?? '').toString();
    if (ct == 'sse_panel' || ct == 'sse_archetype') return;
    final id = item['id']?.toString();
    if (id == null) return;
    try {
      final uri = Uri.parse('$_baseUrl/api/v1/vault/items/$id/star').replace(
        queryParameters: {'user_id': _userId},
      );
      final resp = await http.post(
        uri,
        headers: _authHeaders,
      ).timeout(const Duration(seconds: 5));
      if (resp.statusCode >= 200 && resp.statusCode < 300) {
        setState(() {
          item['starred'] = !(item['starred'] ?? false);
        });
      }
    } catch (_) {}
  }
}

class _VaultItemCard extends StatelessWidget {
  final Map<String, dynamic> item;
  final VoidCallback onTap;
  final VoidCallback onStar;

  const _VaultItemCard({
    required this.item,
    required this.onTap,
    required this.onStar,
  });

  @override
  Widget build(BuildContext context) {
    final name = item['display_name'] ?? 'Untitled';
    final ct = (item['content_type'] ?? 'document').toString();
    final date = item['created_at'] ?? item['updated_at'] ?? '';
    final starred = item['starred'] ?? false;
    final isImage = ct.contains('image') || ct.contains('upload_image') || ct.contains('sse_');
    final thumb = item['thumbnail_url']?.toString();

    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: _VaultDesign.bgElevated,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: _VaultDesign.border),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                if (isImage && thumb != null && thumb.isNotEmpty)
                  _vaultThumbnailIsVideo(thumb, item)
                      ? Container(
                          width: 32,
                          height: 32,
                          color: Colors.black87,
                          alignment: Alignment.center,
                          child: const Icon(Icons.play_circle_filled, color: Colors.white70, size: 22),
                        )
                      : IgnorePointer(
                          child: SizedBox(
                            width: 32,
                            height: 32,
                            child: Image.network(
                              thumb,
                              width: 32,
                              height: 32,
                              fit: BoxFit.contain,
                              webHtmlElementStrategy: WebHtmlElementStrategy.prefer,
                              errorBuilder: (_, __, ___) => const Icon(
                                Icons.image,
                                color: _VaultDesign.gold,
                                size: 32,
                              ),
                            ),
                          ),
                        )
                else
                  Icon(isImage ? Icons.image : Icons.description, color: _VaultDesign.gold, size: 32),
                const Spacer(),
                if (ct.startsWith('sse_'))
                  GestureDetector(
                    onTap: onTap,
                    child: const Padding(
                      padding: EdgeInsets.only(right: 8),
                      child: Text('Open', style: TextStyle(color: _VaultDesign.gold, fontSize: 11)),
                    ),
                  ),
                GestureDetector(
                  onTap: onStar,
                  child: Icon(
                    starred ? Icons.star : Icons.star_border,
                    color: starred ? _VaultDesign.gold : _VaultDesign.textSecondary,
                    size: 18,
                  ),
                ),
              ],
            ),
            const Spacer(),
            Text(
              name.length > 20 ? '${name.substring(0, 20)}…' : name,
              style: const TextStyle(
                color: _VaultDesign.textPrimary,
                fontSize: 12,
                fontWeight: FontWeight.w500,
              ),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
            ),
            const SizedBox(height: 4),
            Text(
              _formatDate(date),
              style: const TextStyle(color: _VaultDesign.textSecondary, fontSize: 10),
            ),
            const SizedBox(height: 4),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
              decoration: BoxDecoration(
                color: _VaultDesign.gold.withOpacity(0.2),
                borderRadius: BorderRadius.circular(4),
              ),
              child: Text(
                _contentTypeLabel(ct),
                style: const TextStyle(color: _VaultDesign.gold, fontSize: 9),
              ),
            ),
          ],
        ),
      ),
    );
  }

  String _formatDate(dynamic d) {
    if (d == null) return '';
    final s = d.toString();
    if (s.length >= 10) return s.substring(0, 10);
    return s;
  }

  String _contentTypeLabel(String ct) {
    if (ct.contains('image')) return 'Image';
    if (ct.contains('document')) return 'Doc';
    if (ct.contains('report')) return 'Report';
    return 'File';
  }
}

class _VaultItemTile extends StatelessWidget {
  final Map<String, dynamic> item;
  final VoidCallback onTap;
  final VoidCallback onStar;

  const _VaultItemTile({
    required this.item,
    required this.onTap,
    required this.onStar,
  });

  @override
  Widget build(BuildContext context) {
    final name = item['display_name'] ?? 'Untitled';
    final ct = (item['content_type'] ?? 'document').toString();
    final date = item['created_at'] ?? item['updated_at'] ?? '';
    final starred = item['starred'] ?? false;
    final isImage = ct.contains('image') || ct.contains('upload_image') || ct.contains('sse_');
    final thumb = item['thumbnail_url']?.toString();

    return ListTile(
      leading: (isImage && thumb != null && thumb.isNotEmpty)
          ? _vaultThumbnailIsVideo(thumb, item)
              ? Container(
                  width: 48,
                  height: 48,
                  color: Colors.black87,
                  alignment: Alignment.center,
                  child: const Icon(Icons.play_circle_filled, color: Colors.white70, size: 32),
                )
              : IgnorePointer(
                  child: SizedBox(
                    width: 48,
                    height: 48,
                    child: Image.network(
                      thumb,
                      width: 48,
                      height: 48,
                      fit: BoxFit.contain,
                      webHtmlElementStrategy: WebHtmlElementStrategy.prefer,
                      errorBuilder: (_, __, ___) => const Icon(
                        Icons.image,
                        color: _VaultDesign.gold,
                        size: 28,
                      ),
                    ),
                  ),
                )
          : Icon(isImage ? Icons.image : Icons.description, color: _VaultDesign.gold, size: 28),
      title: Text(
        name,
        style: const TextStyle(color: _VaultDesign.textPrimary, fontSize: 14),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
      ),
      subtitle: Row(
        children: [
          Text(
            _formatDate(date),
            style: const TextStyle(color: _VaultDesign.textSecondary, fontSize: 11),
          ),
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
            decoration: BoxDecoration(
              color: _VaultDesign.gold.withOpacity(0.2),
              borderRadius: BorderRadius.circular(4),
            ),
            child: Text(
              _contentTypeLabel(ct),
              style: const TextStyle(color: _VaultDesign.gold, fontSize: 9),
            ),
          ),
        ],
      ),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (ct.startsWith('sse_'))
            TextButton(
              onPressed: onTap,
              child: const Text('Open', style: TextStyle(color: _VaultDesign.gold, fontSize: 12)),
            ),
          GestureDetector(
            onTap: onStar,
            child: Icon(
              starred ? Icons.star : Icons.star_border,
              color: starred ? _VaultDesign.gold : _VaultDesign.textSecondary,
            ),
          ),
        ],
      ),
      onTap: onTap,
    );
  }

  String _formatDate(dynamic d) {
    if (d == null) return '';
    final s = d.toString();
    if (s.length >= 10) return s.substring(0, 10);
    return s;
  }

  String _contentTypeLabel(String ct) {
    if (ct.contains('image')) return 'Image';
    if (ct.contains('document')) return 'Doc';
    if (ct.contains('report')) return 'Report';
    return 'File';
  }
}

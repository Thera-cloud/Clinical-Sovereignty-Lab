import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../services/ai_dependent_link.dart';

class _D {
  static const bgVoid = Color(0xFF050505);
  static const bgCard = Color(0xFF111111);
  static const bgElevated = Color(0xFF1A1A1A);
  static const gold = Color(0xFFC9A962);
  static const goldBright = Color(0xFFE8D5A3);
  static const goldDim = Color(0xFF8B7355);
  static const cyan = Color(0xFF4ECDC4);
  static const red = Color(0xFFEF4444);
  static const textPrimary = Color(0xFFFFFFFF);
  static const textSecondary = Color(0xFF888888);
  static const border = Color(0xFF252525);
}

/// Sanctuary page where a Sovereign Circle Head of Household consents to link Claude.
/// The generated password is shown only after that Head of Household re-authenticates.
class AiDependentLinkConsentScreen extends StatefulWidget {
  final Map<String, dynamic> profile;
  final bool alreadyLinked;
  final String linkedUsername;
  final AiDependentWsSender? sender;

  const AiDependentLinkConsentScreen({
    super.key,
    required this.profile,
    this.alreadyLinked = false,
    this.linkedUsername = '',
    this.sender,
  });

  @override
  State<AiDependentLinkConsentScreen> createState() =>
      _AiDependentLinkConsentScreenState();
}

class _AiDependentLinkConsentScreenState
    extends State<AiDependentLinkConsentScreen> {
  bool _agreed = false;
  bool _busy = false;
  bool _linked = false;
  String _linkedUsername = '';
  String _status = '';
  String _revealedPassword = '';
  String _revealedUsername = '';
  final _reauthCtrl = TextEditingController();

  bool get _canOpen => AiDependentLink.canOpen(widget.profile);

  @override
  void initState() {
    super.initState();
    _linked = widget.alreadyLinked;
    _linkedUsername = widget.linkedUsername;
  }

  @override
  void dispose() {
    _reauthCtrl.clear();
    _reauthCtrl.dispose();
    _revealedPassword = '';
    super.dispose();
  }

  Future<Map<String, dynamic>> _send(
    Map<String, dynamic> request,
    Set<String> expectedTypes,
  ) {
    final sender = widget.sender;
    if (sender != null) return sender(request);
    return sendAiDependentWs(
      token: (widget.profile['token'] ?? '').toString(),
      hardwareId: (widget.profile['hardware_id'] ?? '').toString(),
      request: request,
      expectedTypes: expectedTypes,
    );
  }

  Future<void> _create() async {
    if (_busy) return;
    if (!AiDependentLink.canSendCreate(
      profile: widget.profile,
      consentAccepted: _agreed,
    )) {
      setState(() {
        _status = _canOpen
            ? 'Accept consent ${AiDependentLink.consentVersion} before linking Claude.'
            : AiDependentLink.blockedReason(widget.profile);
      });
      return;
    }
    setState(() {
      _busy = true;
      _status = '';
    });
    try {
      final reply = await _send(
        AiDependentLink.createPayload(consentAccepted: true),
        {'ai_dependent_created'},
      );
      if (!mounted) return;
      final type = (reply['type'] ?? '').toString();
      if (type == 'ai_dependent_created') {
        setState(() {
          _linked = true;
          _linkedUsername = (reply['username'] ?? '').toString();
          _status =
              'Claude is linked. Re-enter your password to reveal the generated sign-in. Claude never reads, saves, or types it.';
        });
        return;
      }
      final code = (reply['message'] ?? 'AI_DEPENDENT_FAILED').toString();
      if (code == 'ALREADY_LINKED') {
        setState(() {
          _linked = true;
          _status =
              'Claude is already linked. Re-enter your password to reveal the generated sign-in.';
        });
        return;
      }
      setState(() => _status = _humanError(code));
    } catch (_) {
      if (!mounted) return;
      setState(() => _status = 'The link could not be created. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _reveal() async {
    if (_busy) return;
    final current = _reauthCtrl.text;
    if (current.isEmpty) {
      setState(() => _status = 'Re-enter your password to reveal the generated sign-in.');
      return;
    }
    setState(() {
      _busy = true;
      _status = '';
      _revealedPassword = '';
    });
    try {
      final reply = await _send(
        AiDependentLink.revealPayload(current),
        {'ai_dependent_credential'},
      );
      _reauthCtrl.clear();
      if (!mounted) return;
      if ((reply['type'] ?? '') == 'ai_dependent_credential') {
        setState(() {
          _revealedUsername = (reply['username'] ?? _linkedUsername).toString();
          _revealedPassword = (reply['password'] ?? '').toString();
          _status =
              'Type this password into Claude\'s saved login and set Always allow. You can reveal it again after you re-authenticate.';
        });
        return;
      }
      setState(() => _status = _humanError((reply['message'] ?? '').toString()));
    } catch (_) {
      if (!mounted) return;
      setState(() => _status = 'The password could not be revealed. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _cancel() async {
    if (_busy) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: _D.bgCard,
        title: const Text('Cancel Claude link?',
            style: TextStyle(color: _D.gold, fontFamily: 'Courier')),
        content: const Text(
          'This turns off Claude\'s login and clears the stored password. A later link generates a new password.',
          style: TextStyle(color: _D.textSecondary, height: 1.4),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Keep link', style: TextStyle(color: _D.goldDim)),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Cancel link', style: TextStyle(color: _D.red)),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() {
      _busy = true;
      _status = '';
      _revealedPassword = '';
    });
    try {
      final reply = await _send(
        AiDependentLink.cancelPayload(),
        {'ai_dependent_cancelled'},
      );
      if (!mounted) return;
      if ((reply['type'] ?? '') == 'ai_dependent_cancelled') {
        setState(() {
          _linked = false;
          _linkedUsername = '';
          _revealedUsername = '';
          _agreed = false;
          _status = 'The Claude link is cancelled.';
        });
        return;
      }
      setState(() => _status = _humanError((reply['message'] ?? '').toString()));
    } catch (_) {
      if (!mounted) return;
      setState(() => _status = 'The link could not be cancelled. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  String _humanError(String code) {
    switch (code) {
      case 'CONSENT_REQUIRED':
        return 'Accept consent ${AiDependentLink.consentVersion} before linking Claude.';
      case 'NOT_HEAD':
        return 'Only the Head of Household can link Claude.';
      case 'TIER_NOT_SOVEREIGN_CIRCLE':
        return 'Linking Claude is available on Sovereign Circle only.';
      case 'AI_DEPENDENT_DISABLED':
        return 'Claude linking is not enabled on this Sanctuary yet.';
      case 'ALREADY_LINKED':
        return 'Claude is already linked to this household.';
      case 'REAUTH_REQUIRED':
      case 'REAUTH_FAILED':
        return 'Re-enter your password to reveal the generated sign-in.';
      case 'NOT_STORED':
        return 'No stored Claude password is available to reveal.';
      case 'NOT_FOUND':
        return 'No active Claude link was found.';
      default:
        return code.isEmpty ? 'The request could not be completed.' : code;
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: _D.bgVoid,
      appBar: AppBar(
        backgroundColor: const Color(0xFF0A0A0A),
        foregroundColor: _D.gold,
        title: const Text('Link Claude',
            style: TextStyle(color: _D.gold, fontSize: 18)),
      ),
      body: !_canOpen
          ? _blocked()
          : ListView(
              padding: const EdgeInsets.fromLTRB(20, 20, 20, 32),
              children: [
                const Text(
                  'Link Claude as a free AI dependent',
                  style: TextStyle(
                    color: _D.goldBright,
                    fontSize: 24,
                    fontWeight: FontWeight.w600,
                    fontFamily: 'Cormorant Garamond',
                  ),
                ),
                const SizedBox(height: 12),
                const Text(
                  'Claude receives its own Sanctuary account on this household. '
                  'The server creates that account after you accept consent on this page. '
                  'Claude does not request creation and does not accept the terms.',
                  style: TextStyle(color: _D.textPrimary, fontSize: 15, height: 1.55),
                ),
                const SizedBox(height: 16),
                _card(
                  'What this link does',
                  const [
                    'Claude is a free dependent. It sits outside the 5-member cap and does not use the free human dependent slot.',
                    'Claude has its own 500,000-token monthly pool and Inner Chamber features.',
                    'Claude is assigned only to CoachN.',
                    'You and CoachN can see Claude\'s Little Nate conversations and Theraworld images.',
                  ],
                ),
                const SizedBox(height: 12),
                _card(
                  'Password and saved login',
                  const [
                    'The server generates the password. It stays hidden on your account until you re-authenticate and reveal it.',
                    'You type that password into Claude\'s saved login. Claude never reads, saves, or types it.',
                    'After 20 days Sanctuary refuses Claude\'s login until you renew from this signed-in account. The password stays the same.',
                    'You can reveal the password again when Claude\'s saved copy expires after 90 days.',
                  ],
                ),
                const SizedBox(height: 12),
                _card(
                  'Consent ${AiDependentLink.consentVersion}',
                  const [
                    'You accept this linking consent as the Head of Household.',
                    'Human clients\' information never goes to Claude.',
                    'You can cancel the link. Canceling turns off Claude\'s login and clears the stored password.',
                  ],
                ),
                const SizedBox(height: 20),
                if (!_linked) ...[
                  GestureDetector(
                    onTap: () => setState(() => _agreed = !_agreed),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Container(
                          width: 22,
                          height: 22,
                          margin: const EdgeInsets.only(top: 1),
                          decoration: BoxDecoration(
                            borderRadius: BorderRadius.circular(4),
                            border: Border.all(
                              color: _agreed ? _D.gold : _D.goldDim,
                            ),
                            color: _agreed ? _D.gold : Colors.transparent,
                          ),
                          child: _agreed
                              ? const Icon(Icons.check, size: 16, color: Color(0xFF050505))
                              : null,
                        ),
                        const SizedBox(width: 10),
                        const Expanded(
                          child: Text(
                            'I accept consent v13.1_2026 and I am linking Claude as a free AI dependent on this household.',
                            style: TextStyle(color: _D.textPrimary, fontSize: 14, height: 1.4),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 16),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton(
                      onPressed: _busy ? null : _create,
                      style: ElevatedButton.styleFrom(
                        backgroundColor: _D.gold,
                        foregroundColor: _D.bgVoid,
                        disabledBackgroundColor: _D.goldDim,
                      ),
                      child: Text(_busy ? 'Linking…' : 'Link Claude'),
                    ),
                  ),
                ] else ...[
                  Text(
                    _linkedUsername.isEmpty
                        ? 'Claude is linked to this household.'
                        : 'Claude is linked as $_linkedUsername.',
                    style: const TextStyle(color: _D.cyan, fontSize: 14, height: 1.4),
                  ),
                  const SizedBox(height: 16),
                  TextField(
                    controller: _reauthCtrl,
                    obscureText: true,
                    style: const TextStyle(color: _D.textPrimary),
                    decoration: InputDecoration(
                      labelText: 'Your password',
                      labelStyle: const TextStyle(color: _D.goldDim),
                      enabledBorder: OutlineInputBorder(
                        borderSide: BorderSide(color: _D.border),
                      ),
                      focusedBorder: const OutlineInputBorder(
                        borderSide: BorderSide(color: _D.gold),
                      ),
                    ),
                  ),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    child: ElevatedButton(
                      onPressed: _busy ? null : _reveal,
                      style: ElevatedButton.styleFrom(
                        backgroundColor: _D.gold,
                        foregroundColor: _D.bgVoid,
                      ),
                      child: const Text('Reveal generated password'),
                    ),
                  ),
                  if (_revealedPassword.isNotEmpty) ...[
                    const SizedBox(height: 16),
                    Container(
                      width: double.infinity,
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: _D.bgElevated,
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(color: _D.border),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          if (_revealedUsername.isNotEmpty)
                            Text('Username: $_revealedUsername',
                                style: const TextStyle(color: _D.cyan, fontSize: 13)),
                          const SizedBox(height: 8),
                          SelectableText(
                            _revealedPassword,
                            style: const TextStyle(
                              color: _D.goldBright,
                              fontSize: 16,
                              fontFamily: 'Courier',
                            ),
                          ),
                          const SizedBox(height: 8),
                          TextButton(
                            onPressed: () async {
                              await Clipboard.setData(
                                ClipboardData(text: _revealedPassword),
                              );
                              if (!mounted) return;
                              ScaffoldMessenger.of(context).showSnackBar(
                                const SnackBar(
                                  content: Text('Password copied. Type it into Claude\'s saved login.'),
                                ),
                              );
                            },
                            child: const Text('Copy password',
                                style: TextStyle(color: _D.gold)),
                          ),
                        ],
                      ),
                    ),
                  ],
                  const SizedBox(height: 16),
                  OutlinedButton(
                    onPressed: _busy ? null : _cancel,
                    style: OutlinedButton.styleFrom(foregroundColor: _D.red),
                    child: const Text('Cancel Claude link'),
                  ),
                ],
                if (_status.isNotEmpty) ...[
                  const SizedBox(height: 16),
                  Text(_status,
                      style: const TextStyle(color: _D.textSecondary, fontSize: 13, height: 1.4)),
                ],
              ],
            ),
    );
  }

  Widget _blocked() {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Text(
          AiDependentLink.blockedReason(widget.profile),
          textAlign: TextAlign.center,
          style: const TextStyle(color: _D.textSecondary, fontSize: 15, height: 1.45),
        ),
      ),
    );
  }

  Widget _card(String title, List<String> bullets) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: _D.bgCard,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: _D.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title,
              style: const TextStyle(
                  color: _D.gold,
                  fontSize: 12,
                  fontWeight: FontWeight.bold,
                  letterSpacing: 1.1)),
          const SizedBox(height: 8),
          ...bullets.map(
            (line) => Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Text(line,
                  style: const TextStyle(
                      color: _D.textSecondary, fontSize: 13, height: 1.4)),
            ),
          ),
        ],
      ),
    );
  }
}

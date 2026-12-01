import 'dart:js_interop';
import 'dart:js_interop_unsafe';

bool _installed = false;

const String _assistantFloatShell = r'''
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Session Assistant</title>
<style>
  html,body{margin:0;height:100%;background:#0A0A0F;color:#fff;font:13px/1.4 -apple-system,BlinkMacSystemFont,sans-serif;}
  body{display:flex;flex-direction:column;height:100%;box-sizing:border-box;}
  header{padding:10px 12px 8px;border-bottom:1px solid rgba(201,169,98,.35);display:flex;align-items:center;gap:8px;}
  header h1{font-size:13px;margin:0;flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  header button{background:transparent;color:#4ECDC4;border:1px solid rgba(78,205,196,.4);border-radius:8px;padding:4px 8px;cursor:pointer;}
  #modes{display:flex;gap:4px;padding:8px 12px 0;}
  #modes button{background:transparent;color:#9a9a9a;border:1px solid rgba(255,255,255,.12);border-radius:8px;padding:3px 8px;cursor:pointer;text-transform:capitalize;}
  #modes button.on{color:#4ECDC4;border-color:#4ECDC4;background:rgba(78,205,196,.15);}
  #metrics{padding:8px 12px;color:#bbb;}
  #metrics div{display:flex;justify-content:space-between;padding:2px 0;}
  #metrics span{color:#888;}
  #chat{flex:1;overflow:auto;margin:0 12px;padding:8px;background:#12121A;border:1px solid rgba(157,78,221,.25);border-radius:10px;}
  .bubble{max-width:92%;margin:0 0 6px;padding:6px 8px;border-radius:8px;border:1px solid rgba(255,255,255,.12);}
  .nate{background:rgba(157,78,221,.15);border-color:rgba(157,78,221,.35);}
  .you{margin-left:auto;background:rgba(255,255,255,.06);}
  .who{font-size:9px;font-weight:700;color:#9D4EDD;margin-bottom:2px;}
  .you .who{color:rgba(255,255,255,.55);}
  .body{color:rgba(255,255,255,.75);white-space:pre-wrap;}
  .empty,.busy{color:rgba(255,255,255,.4);text-align:center;font-size:12px;}
  .busy{font-style:italic;color:#4ECDC4;text-align:left;}
  form{display:flex;gap:6px;padding:8px 12px 12px;}
  input{flex:1;background:rgba(255,255,255,.04);color:#fff;border:1px solid rgba(255,255,255,.1);border-radius:10px;padding:8px 10px;}
  form button{background:transparent;border:0;color:#9D4EDD;font-weight:700;cursor:pointer;}
</style>
</head>
<body>
<header>
  <h1 id="name">Session Assistant</h1>
  <button id="dock" type="button">Dock</button>
</header>
<div id="modes"></div>
<div id="metrics">
  <div><span>Crisis Baseline</span><b id="crisis">-</b></div>
  <div><span>Shame Index</span><b id="shame">-</b></div>
  <div><span>Reactivity</span><b id="react">-</b></div>
</div>
<div id="chat"></div>
<form id="askform">
  <input id="ask" placeholder="Ask Nate…" autocomplete="off">
  <button id="send" type="submit">Send</button>
</form>
<script>
(function(){
  var port = null;
  function send(obj){ if (port) port.postMessage(obj); }
  function el(tag, cls, text){
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function render(s){
    document.getElementById('name').textContent = 'Session Assistant: ' + (s.clientName || 'Client');
    var modes = document.getElementById('modes');
    modes.textContent = '';
    ['observe','suggest','challenge'].forEach(function(m){
      var b = el('button', s.mode === m ? 'on' : '', m);
      b.onclick = function(){ send({action:'mode', mode:m}); };
      modes.appendChild(b);
    });
    document.getElementById('crisis').textContent = s.crisis || '-';
    document.getElementById('shame').textContent = s.shame || '-';
    document.getElementById('react').textContent = s.reactivity || '-';
    var chat = document.getElementById('chat');
    chat.textContent = '';
    var items = s.chat || [];
    if (!items.length && !s.busy) chat.appendChild(el('div','empty','Ask Nate about this client.'));
    items.forEach(function(m){
      var isNate = m.role === 'nate';
      var box = el('div', isNate ? 'bubble nate' : 'bubble you');
      box.appendChild(el('div','who', isNate ? (m.memory ? 'Nate · memory' : 'Nate') : 'You'));
      box.appendChild(el('div','body', m.content || ''));
      chat.appendChild(box);
    });
    if (s.busy) chat.appendChild(el('div','busy','Nate is thinking…'));
    chat.scrollTop = chat.scrollHeight;
    document.getElementById('ask').disabled = !!s.busy;
    document.getElementById('send').disabled = !!s.busy;
  }
  window.addEventListener('message', function(e){
    if (!e.data || e.data.type !== 'port' || !e.ports || !e.ports[0]) return;
    port = e.ports[0];
    port.start();
    port.onmessage = function(ev){ render(ev.data || {}); };
  });
  document.getElementById('askform').addEventListener('submit', function(e){
    e.preventDefault();
    var input = document.getElementById('ask');
    var text = (input.value || '').trim();
    if (!text) return;
    input.value = '';
    send({action:'ask', text:text});
  });
  document.getElementById('dock').onclick = function(){ send({action:'close'}); };
})();
</script>
</body>
</html>
''';

const String _installJs = r'''
window.__lnOpenAssistantFloat = async function(onMsg) {
  if (!window.documentPictureInPicture) return false;
  try {
    if (window.__lnAssistantPip) {
      try { window.__lnAssistantPip.close(); } catch (e) {}
    }
    var pip = await documentPictureInPicture.requestWindow({width: 380, height: 700});
    pip.document.open();
    pip.document.write(window.__lnAssistantShell || '');
    pip.document.close();
    var channel = new MessageChannel();
    pip.postMessage({type:'port'}, '*', [channel.port2]);
    channel.port1.onmessage = function(e) { try { onMsg(e.data); } catch (err) {} };
    window.__lnAssistantPort = channel.port1;
    window.__lnAssistantPip = pip;
    if (window.__lnAssistantPending) channel.port1.postMessage(window.__lnAssistantPending);
    pip.addEventListener('pagehide', function() {
      window.__lnAssistantPort = null;
      window.__lnAssistantPip = null;
      try { onMsg({action:'closed'}); } catch (err) {}
    });
    return true;
  } catch (e) {
    return false;
  }
};
window.__lnPushAssistantFloat = function(state) {
  window.__lnAssistantPending = state;
  if (window.__lnAssistantPort) {
    try { window.__lnAssistantPort.postMessage(state); } catch (e) {}
  }
};
window.__lnCloseAssistantFloat = function() {
  try { if (window.__lnAssistantPip) window.__lnAssistantPip.close(); } catch (e) {}
  window.__lnAssistantPip = null;
  window.__lnAssistantPort = null;
};
''';

void _ensureInstalled() {
  if (_installed) return;
  globalContext.callMethod('eval'.toJS, _installJs.toJS);
  globalContext['__lnAssistantShell'] = _assistantFloatShell.toJS;
  _installed = true;
}

bool sessionAssistantCanFloat() {
  _ensureInstalled();
  return globalContext['documentPictureInPicture'] != null;
}

Map<String, dynamic> _asMap(JSAny? data) {
  final decoded = data.dartify();
  if (decoded is Map) {
    return decoded.map((key, value) => MapEntry(key.toString(), value));
  }
  return {};
}

Future<bool> openSessionAssistantFloat(
  void Function(Map<String, dynamic> message) onMessage,
) async {
  _ensureInstalled();
  if (globalContext['documentPictureInPicture'] == null) return false;
  try {
    void onJs(JSAny? data) => onMessage(_asMap(data));
    final result = globalContext.callMethod<JSPromise>(
      '__lnOpenAssistantFloat'.toJS,
      onJs.toJS,
    );
    final ok = (await result.toDart).dartify();
    return ok == true;
  } catch (_) {
    return false;
  }
}

void pushSessionAssistantFloat(Map<String, dynamic> state) {
  if (!_installed) return;
  globalContext.callMethod(
    '__lnPushAssistantFloat'.toJS,
    state.jsify(),
  );
}

void closeSessionAssistantFloat() {
  if (!_installed) return;
  globalContext.callMethod('__lnCloseAssistantFloat'.toJS);
}

#!/usr/bin/env python3
"""충무교회 챗봇 테스트 서버 (표준 라이브러리만 사용, 윈도우 임베디드 파이썬 호환).

- GET  /            : 챗봇 화면 (FAQ 버튼 + 성도 전용 검색)
- GET  /api/faq     : FAQ 목록 (일반인 공개)
- POST /api/search  : {"q": "...", "pin": "..."} PIN 틀리면 403
설정은 config.json 에서 읽는다 (index_dir, port, pin).
"""
import json, os, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from search_core import Searcher  # noqa: E402
try:
    from explain import explain  # noqa: E402
except ImportError:  # explain.py가 아직 없으면 검색만 동작
    def explain(cfg, q, results):
        return None

BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, 'config.json'), encoding='utf-8') as fh:
    CFG = json.load(fh)
INDEX_DIR = CFG.get('index_dir') or os.path.join(BASE, 'index')
if not os.path.isabs(INDEX_DIR):
    INDEX_DIR = os.path.join(BASE, INDEX_DIR)
PORT = int(CFG.get('port', 8765))
PIN = str(CFG.get('pin', ''))
with open(os.path.join(BASE, 'data', 'faq.json'), encoding='utf-8') as fh:
    FAQ = [i for i in json.load(fh)['items'] if i.get('grade') == 'public']

SEARCHER = Searcher(INDEX_DIR)


PAGE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>충무교회 챗봇 (테스트 v11)</title>
<style>
:root{--ink:#243447;--muted:#6b7a8d;--teal:#1f7a72;--teal-d:#155e57;--bg:#f3f6f5;--card:#fff;--line:#dde6e3;--gold:#c9a45c}
*{box-sizing:border-box}body{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;background:var(--bg);color:var(--ink);margin:0;line-height:1.65}
.wrap{max-width:760px;margin:0 auto;padding:0 16px 48px}
header{background:linear-gradient(135deg,#174f4a,#1f7a72 60%,#2a9d8f);color:#fff;border-radius:0 0 22px 22px;padding:34px 26px 26px;margin:0 -16px 22px;box-shadow:0 8px 24px rgba(21,94,87,.25)}
header .church{font-size:13px;letter-spacing:.18em;opacity:.85}
header h1{margin:4px 0 6px;font-size:30px}
header p{margin:0;opacity:.92;font-size:15px}
.flow{display:flex;align-items:center;gap:6px;margin:18px 0 4px;flex-wrap:wrap}
.flow .step{background:rgba(255,255,255,.16);border:1px solid rgba(255,255,255,.35);border-radius:999px;padding:5px 13px;font-size:13px}
.flow .arrow{opacity:.7;font-size:13px}
h2{font-size:19px;margin:30px 0 4px;display:flex;align-items:center;gap:8px}
h2::before{content:'';width:5px;height:19px;background:var(--gold);border-radius:3px}
.sub{color:var(--muted);font-size:14px;margin:0 0 14px}
.faq-q{display:flex;justify-content:space-between;align-items:center;width:100%;text-align:left;background:var(--card);border:1px solid var(--line);border-radius:14px;margin:10px 0 0;padding:15px 18px;font-size:16px;font-weight:600;color:var(--ink);cursor:pointer;box-shadow:0 2px 8px rgba(36,52,71,.05)}
.faq-q:hover{border-color:var(--teal)}
.faq-q .chev{color:var(--teal);font-weight:400;transition:transform .2s}
.faq-q.open{background:var(--teal);border-color:var(--teal);color:#fff}
.faq-q.open .chev{color:#fff;transform:rotate(180deg)}
.ans{display:none;background:var(--card);border:1px solid var(--line);border-left:5px solid var(--teal);border-radius:0 14px 14px 0;padding:16px 18px;margin:8px 0 14px;box-shadow:0 2px 8px rgba(36,52,71,.05)}
.ans.show{display:block}
.src{display:inline-block;margin-top:10px;background:#eef4f2;color:var(--teal-d);font-size:12.5px;padding:3px 10px;border-radius:999px;word-break:break-all}
.search-box{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:18px;box-shadow:0 2px 10px rgba(36,52,71,.06)}
.row{display:flex;gap:8px;flex-wrap:wrap}
input{font-size:16px;padding:12px 14px;border:1px solid var(--line);border-radius:10px;font-family:inherit}
input:focus{outline:2px solid var(--teal);border-color:transparent}
#pin{width:110px}#q{flex:1;min-width:200px}
.go{background:var(--teal);color:#fff;border:0;border-radius:10px;padding:12px 26px;font-size:16px;font-weight:700;cursor:pointer}
.go:hover{background:var(--teal-d)}
.result{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:18px;margin:14px 0;box-shadow:0 3px 12px rgba(36,52,71,.06)}
.result .num{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:50%;background:var(--teal);color:#fff;font-size:14px;font-weight:700;margin-bottom:8px}
.result p{margin:0;white-space:pre-line}
.card-foot{margin-top:12px;border-top:1px dashed var(--line);padding-top:10px}
.card-note{color:var(--muted);font-size:12.5px;margin:0}
.more-btn{margin-top:12px;background:#eef4f2;border:1px solid var(--line);color:var(--teal-d);border-radius:999px;padding:7px 16px;font-size:14px;font-weight:700;cursor:pointer;font-family:inherit}
.more-btn:hover{border-color:var(--teal)}
.more-body{display:none;margin-top:12px;border-top:1px dashed var(--line);padding-top:12px}
.more-body.show{display:block}
.more-body p{margin:0 0 10px}
.more-note{color:var(--muted);font-size:12.5px;margin:0}
mark{background:#fff1b8;padding:0 2px;border-radius:3px}
.result .head{display:flex;align-items:center;gap:9px;margin-bottom:9px}
.result .badge{width:34px;height:34px;border-radius:10px;display:inline-flex;align-items:center;justify-content:center;color:#fff;font-weight:800;font-size:15px;flex:none}
.result .stitle{font-weight:700;font-size:15px;word-break:break-all}
.ref{background:#e8f0fe;color:#2456a6;border-radius:6px;padding:0 5px;font-weight:600;white-space:nowrap}
.quote{border-left:4px solid var(--gold);background:#fdfaf2;padding:8px 12px;margin:8px 0;border-radius:0 8px 8px 0}
ol.struct{margin:6px 0;padding-left:22px}ol.struct li{margin:4px 0}
.keyinfo{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.keyinfo span{background:#eef4f2;border:1px solid var(--line);border-radius:10px;padding:6px 12px;font-weight:700;color:var(--teal-d)}
.explain{background:#fff;border:2px solid var(--teal);border-radius:16px;padding:18px;margin:14px 0;box-shadow:0 3px 12px rgba(36,52,71,.08)}
.explain h3{margin:0 0 10px;color:var(--teal-d);font-size:17px}
.explain .body{white-space:pre-line}
.notice{background:#fdf6e7;border:1px solid #ecd9a8;border-radius:14px;padding:16px 18px;margin:14px 0}
.loading{text-align:center;color:var(--muted);padding:22px}
.spinner{width:34px;height:34px;border:4px solid var(--line);border-top-color:var(--teal);border-radius:50%;margin:0 auto 10px;animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
footer{text-align:center;color:var(--muted);font-size:13px;margin-top:36px}
@media(max-width:560px){header h1{font-size:25px}.row{flex-direction:column}#pin,#q,.go{width:100%}}
</style></head><body><div class="wrap">
<header><div class="church">CHUNGMU CHURCH · 테스트 v11</div><h1>충무교회 챗봇</h1>
<p>복음으로 사람을 살리고 키우고 고치는 생명공동체</p>
<div class="flow"><span class="step">질문하기</span><span class="arrow">→</span><span class="step">자료에서 찾기</span><span class="arrow">→</span><span class="step">출처와 함께 확인</span></div></header>
<h2>자주 묻는 질문</h2><p class="sub">질문을 한 번 누르면 답이 펼쳐지고, 다시 누르면 접힙니다.</p><div id="faq"></div>
<h2>성도 전용 자료 검색</h2><p class="sub">PIN을 입력한 성도만 자료 검색을 사용할 수 있습니다. 검색 결과는 자료 문단과 출처를 함께 보여줍니다.</p>
<div class="search-box"><div class="row">
<input id="pin" type="password" placeholder="PIN" inputmode="numeric">
<input id="q" placeholder="궁금한 내용을 입력하세요 (예: 성육신)">
<button class="go" onclick="go()">검색</button></div></div>
<div id="out"></div>
<footer>충무교회 챗봇 테스트 v11 · 답변은 교회 자료를 근거로 합니다</footer>
</div>
<script>
function esc(t){var d=document.createElement('div');d.textContent=t==null?'':String(t);return d.innerHTML;}
var PALETTE=['#1f7a72','#2456a6','#8a5aa6','#b26a2e','#a63d5c','#4a7a2e','#2e6f8e','#7a4a2e'];
function srcColor(t){var h=0;for(var i=0;i<t.length;i++)h=(h*31+t.charCodeAt(i))>>>0;return PALETTE[h%PALETTE.length];}
function highlight(html,terms){(terms||[]).forEach(function(t){if(t.length<2)return;
html=html.split(t).join('<mark>'+t+'</mark>');
});return html;}
function renderPreview(text,terms){
var html=highlight(esc(text),terms);
// 성경 구절 참조 (예: 요 2:19, 창 1:26-27) 강조
html=html.replace(/([가-힣]{1,4}\s?\d{1,3}:\d{1,3}(?:[-~]\d{1,3})?)/g,'<span class="ref">$1</span>');
// 인용문(“...”)은 인용 박스로
html=html.replace(/“([^”]{20,})”/g,'<div class="quote">“$1”</div>');
// 번호 목록 구조 (1) ... 2) ...) 줄바꿈으로 보이게
html=html.replace(/\s(\d{1,2}[).])\s/g,'<br><b>$1</b> ');
return html;}
function keyInfo(answer){
var found=[],re=/(오전\s?\d{1,2}:\d{2}|오후\s?\d{1,2}:\d{2}|\d{2,3}-\d{3,4}-\d{4}|\d+층\s?[가-힣]+|매주일[^,.]*|매월[^,.]*)/g,m;
while((m=re.exec(answer))&&found.length<6){if(found.indexOf(m[1])<0)found.push(m[1]);}
return found.length?'<div class="keyinfo">'+found.map(function(x){return '<span>'+esc(x)+'</span>';}).join('')+'</div>':'';}
fetch('/api/faq').then(r=>r.json()).then(d=>{const el=document.getElementById('faq');
d.items.forEach(i=>{const b=document.createElement('button');b.className='faq-q';
b.setAttribute('aria-expanded','false');
b.innerHTML='<span>'+esc(i.question)+'</span><span class="chev">▾</span>';
const a=document.createElement('div');a.className='ans';
a.innerHTML=esc(i.answer)+keyInfo(i.answer)+'<br><span class="src">출처 · '+esc(i.source)+'</span>';
b.onclick=()=>{const open=a.classList.toggle('show');
b.classList.toggle('open',open);
b.setAttribute('aria-expanded',open?'true':'false');};
el.appendChild(b);el.appendChild(a);});});
function toggleMore(btn){var body=btn.nextElementSibling;
var open=body.classList.toggle('show');
btn.textContent=open?'접기 ▴':'더 보기 ▾';
btn.setAttribute('aria-expanded',open?'true':'false');}
document.getElementById('q').addEventListener('keydown',e=>{if(e.key==='Enter')go();});
function go(){const out=document.getElementById('out');
out.innerHTML='<div class="loading"><div class="spinner"></div>자료에서 찾고 있습니다...</div>';
fetch('/api/search',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({q:document.getElementById('q').value,pin:document.getElementById('pin').value})})
.then(async r=>{const d=await r.json();
if(!r.ok){out.innerHTML='<div class="notice">'+esc(d.error)+'</div>';return;}
if(!d.results.length){out.innerHTML='<div class="notice">자료에서 확인되지 않습니다. 다른 표현으로 다시 검색해 보세요.</div>';return;}
var ex='';
if(d.explanation){ex='<div class="explain"><h3>자료를 근거로 한 설명</h3><div class="body">'+esc(d.explanation.text)+'</div>'+
(d.explanation.sources&&d.explanation.sources.length?'<div class="keyinfo">'+d.explanation.sources.map(function(s){return '<span>['+s.n+'] '+esc(s.title)+'</span>';}).join('')+'</div>':'')+'</div>';}
out.innerHTML=ex+'<p class="sub">근거 자료 '+d.results.length+'건 · 핵심어: '+esc((d.terms||[]).join(', '))+'</p>'+
d.results.map((x,i)=>{var c=srcColor(x.title);
var more=(x.more&&x.more.length)?x.more:[];
var tail=(x.truncated&&!/[.!?…。」”]$/.test(x.preview))?' …':'';
var btn='',body='',note='';
if(more.length){
btn='<button class="more-btn" aria-expanded="false" onclick="toggleMore(this)">더 보기 ▾ (다음 문단 '+more.length+'개)</button>';
body='<div class="more-body">'+more.map(function(t){
return '<p>'+renderPreview(t,d.terms)+'</p>';}).join('')+'</div>';}
if(x.merged)note='※ 문단 중간 일부는 인덱스에 없어 생략(…)된 채 다음 문단으로 이어집니다.';
else if(!more.length&&x.truncated)note='※ 이 문단의 뒷부분은 인덱스에 없어 여기까지만 표시됩니다.';
else if(!more.length)note='※ 이 문단이 해당 부분의 전체입니다.';
var foot='<div class="card-foot">'+btn+body+(note?'<p class="card-note">'+note+'</p>':'')+'</div>';
return '<div class="result" style="border-top:4px solid '+c+'"><div class="head">'+
'<span class="badge" style="background:'+c+'">'+esc(x.title.replace(/^[^가-힣a-zA-Z]+/,'').charAt(0)||'자')+'</span>'+
'<span class="stitle">'+esc(x.title)+'</span></div>'+
'<p>'+renderPreview(x.preview,d.terms)+tail+'</p>'+foot+'</div>';}).join('');})
.catch(()=>{out.innerHTML='<div class="notice">서버에 연결하지 못했습니다. 챗봇이 켜져 있는지 확인해 주세요.</div>';});}
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        data = body if isinstance(body, bytes) else body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == '/':
            self._send(200, PAGE, 'text/html; charset=utf-8')
        elif self.path == '/api/faq':
            self._send(200, json.dumps({'items': FAQ}, ensure_ascii=False))
        else:
            self._send(404, json.dumps({'error': 'not found'}, ensure_ascii=False))

    def do_POST(self):
        if self.path != '/api/search':
            return self._send(404, json.dumps({'error': 'not found'}, ensure_ascii=False))
        try:
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        except Exception:
            return self._send(400, json.dumps({'error': '잘못된 요청입니다.'}, ensure_ascii=False))
        if PIN == '1234':
            return self._send(403, json.dumps(
                {'error': '기본 PIN(1234) 상태에서는 검색이 막혀 있습니다. '
                          'config.json에서 PIN을 먼저 바꾸고 서버를 다시 시작하세요.'},
                ensure_ascii=False))
        if not PIN or str(body.get('pin', '')) != PIN:
            return self._send(403, json.dumps(
                {'error': '성도 전용 기능입니다. PIN이 올바르지 않습니다.'}, ensure_ascii=False))
        q = str(body.get('q', '')).strip()
        if not q:
            return self._send(400, json.dumps({'error': '질문을 입력하세요.'}, ensure_ascii=False))
        t = time.time()
        try:
            results, terms, _total = SEARCHER.search(q)
        except Exception as e:
            return self._send(500, json.dumps(
                {'error': f'검색 오류: {e} (인덱스 파일 위치를 확인하세요)'}, ensure_ascii=False))
        explanation = explain(CFG, q, results) if results else None
        self._send(200, json.dumps({'results': results, 'terms': terms,
                                    'explanation': explanation,
                                    'ms': round((time.time() - t) * 1000)}, ensure_ascii=False))

    def log_message(self, fmt, *args):
        sys.stderr.write('%s - %s\n' % (self.address_string(), fmt % args))



def _ensure_share_bats():
    """테스트 공유 배치파일을 최신 껍데기로 다시 쓴다.

    구버전 업데이트 프로그램은 공유 배치파일을 받아오지 않으므로,
    서버 시작 때 여기서 직접 써 줘야 옛 파일이 남지 않는다.
    """
    tmpl = ("@echo off\r\ncd /d %~dp0\r\n"
            "if not exist python\\python.exe (\r\n"
            "  echo [ERROR] python\\python.exe not found. "
            "Please check the chatbot folder.\r\n"
            "  pause\r\n  exit /b\r\n)\r\n"
            "python\\python.exe update.py {arg}\r\necho.\r\npause\r\n")
    for name, arg in [('테스트_공유_시작.bat', 'share'),
                      ('테스트_공유_종료.bat', 'share-stop')]:
        try:
            with open(os.path.join(BASE, name), 'w', encoding='ascii',
                      newline='') as fh:
                fh.write(tmpl.format(arg=arg))
        except OSError:
            pass


if __name__ == '__main__':
    _ensure_share_bats()
    with open(os.path.join(BASE, 'chatbot.pid'), 'w', encoding='utf-8') as fh:
        fh.write(str(os.getpid()))
    if PIN == '1234':
        print('경고: 기본 PIN(1234)입니다. config.json에서 PIN을 바꾸기 전에는 검색이 막힙니다.')
    missing = [f'shard-{i}.db' for i in range(4)
               if not os.path.exists(os.path.join(INDEX_DIR, f'shard-{i}.db'))]
    print(f'충무교회 챗봇 서버 시작: http://localhost:{PORT}')
    print(f'인덱스 폴더: {INDEX_DIR}')
    if missing:
        print(f'경고: 인덱스 파일이 없습니다: {missing} (FAQ는 동작, 검색은 오류)')
        print('인덱스_만들기.bat을 실행해 원본 MD 자료에서 인덱스를 만드세요.')
    else:
        threading.Thread(target=SEARCHER.warm, daemon=True).start()
    server = ThreadingHTTPServer(('0.0.0.0', PORT), Handler)
    if os.environ.get('CHATBOT_OPEN_BROWSER') == '1':
        threading.Timer(0.5, webbrowser.open,
                        args=(f'http://localhost:{PORT}',)).start()
    server.serve_forever()

#!/usr/bin/env python3
"""충무교회 챗봇 테스트 서버 (표준 라이브러리만 사용, 윈도우 임베디드 파이썬 호환).

- GET  /            : 챗봇 화면 (FAQ 버튼 + 성도 전용 검색)
- GET  /api/faq     : FAQ 목록 (일반인 공개)
- POST /api/search  : {"q": "...", "pin": "..."} PIN 틀리면 403
설정은 config.json 에서 읽는다 (index_dir, port, pin).
"""
import hmac, json, os, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from search_core import Searcher, detect_intent  # noqa: E402
import urllib.error, urllib.request  # noqa: E402

# --- AI 설명 기능 내장 (v18) ---
# 구버전 업데이트 프로그램은 explain.py를 받아오지 않으므로, 설명 코드를
# server.py 안에 넣어 업데이트 한 번으로 반드시 동작하게 한다.
# explain.py 파일도 같은 내용으로 함께 배포한다.
NOT_FOUND = '자료에서 확인되지 않습니다.'
# 실천 질문에 검수된 답변이 없을 때 표시 (v17, 사용자 결정)
PENDING_TEXT = ('답변 대기중입니다. 이 질문은 아직 검수된 답변이 '
                '준비되지 않았습니다. 담당 교역자에게 문의해 주세요.')
MAX_PASSAGES = 8
MAX_PASSAGE_CHARS = 1300
MIN_TOTAL_CHARS = 200
DEFAULT_GEMINI_MODEL = 'gemini-3.8-flash'
# 503(과부하) 시 바꿔 쓸 무료 티어 모델 (공식 문서 2026-12-23 확인)
GEMINI_FALLBACK_MODELS = ['gemini-3.6-flash',
                          'gemini-3.5-flash-lite',
                          'gemini-3.1-flash-lite']
FALLBACK_GEMINI_MODEL = GEMINI_FALLBACK_MODELS[1]
# 재시도를 포함해 사용자가 기다리는 전체 시간 상한(초)
GEMINI_TOTAL_TIMEOUT = 100

SYSTEM_PROMPT = """너는 충무교회 챗봇의 설명 도우미다. 아래 규칙을 반드시 지켜라.

1. [자료]에 주어진 문단을 우선 근거로 답하라. 자료가 충분하면 자료만으로 설명하라.
2. 자료가 부족하거나 질문에 직접 답하기 어려우면 거부하지 마라. 관련 자료가 있으면 그 자료를 먼저 쓰고, 부족한 부분은 복음주의 개신교의 일반 신학 지식으로 보완해 답을 완성하라. 보완한 문단이나 항목 앞에는 [보완]이라고 표시하라. 보완 내용을 자료에 있는 것처럼 속이지 마라. "자료에서 확인되지 않습니다"라고만 답하지 마라.
3. 설명은 충분히 자세하게 하라. 전체 길이는 1,200~2,000자 정도를 목표로 하되, 같은 말을 반복해 길이를 채우지 마라.
4. 답변 구조는 다음 순서를 기본으로 하라. 해당 내용이 자료에 없으면 일반 신학 지식으로 보완하되 [보완]으로 표시하라. 특히 '흔한 오해와 구분점'은 자료에 명시됐거나 널리 알려진 구분인 경우에만 쓰라.
   ■ 개념 정의: 질문한 개념이 무엇인지 3~4문장으로 풀어 설명
   ■ 성경 근거: 자료에 나온 성경 구절을 각각 밝히고, 그 구절이 무엇을 말하는지 자료의 설명대로 정리
   ■ 핵심 내용: 자료가 말하는 핵심을 4~6개 항목으로, 항목마다 소제목과 2~3문장 설명
   ■ 왜 중요한가: 자료가 말하는 이 개념의 의미와 중요성
   ■ 흔한 오해와 구분점: 자료에 명시된 오해나 비슷한 개념과의 구분
   ■ 정리: 전체를 한두 문장으로 요약
5. 각 소제목은 '■ 소제목' 형식으로 한 줄에 쓰고, 핵심 내용 항목은 '- 소제목: 설명' 형식으로 쓰라. 강조할 핵심어는 **핵심어**처럼 표시하라.
6. 자료를 근거로 한 문단이나 항목 끝에는 근거 자료 번호를 [1], [2]처럼 표시하라. 여러 자료가 근거이면 [1][3]처럼 함께 표시하라. 일반 신학 지식으로 보완한 부분에는 자료 번호를 붙이지 말고 [보완] 표시만 하라.
7. 자료끼리 견해가 다르면 한쪽으로 단정하지 말고, 자료마다 어떻게 말하는지 구분해 밝혀라.
8. 한국어로, 성도가 이해하기 쉽게 쓰되 신학 용어는 자료의 표현을 그대로 쓰라. 어려운 용어가 나오면 쉽게 풀어 설명하라.
9. 자료 문장을 길게 그대로 베끼지 말고 요약하라. 직접 인용은 짧게만 하라.
10. 이단·사이비 교리를 옹호하거나 그 주장을 사실처럼 전하지 마라. 자료가 비판하는 내용은 비판으로 전하라.
11. 특정 단체·인물을 비판하는 자료만으로 개념 전체를 설명하지 마라. 개념의 정의와 핵심은 정통 신학 자료를 우선하고, 비판 자료는 그 비판 맥락을 밝혀 구분하라.
12. 한쪽 견해만으로 단정하지 말고, 자료에 나타난 범위 안에서 균형 있게 설명하라. 자료가 한쪽으로 치우쳐 있으면 그 한계를 밝혀라."""


class ExplainError(Exception):
    def __init__(self, message, status='error', detail=''):
        super().__init__(message)
        self.message = message
        self.status = status
        self.detail = detail


def _clean_secret(value):
    text = str(value or '').strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        text = text[1:-1].strip()
    return ''.join(text.split())


def _log(message):
    try:
        sys.stderr.write('[AI 설명] ' + message + '\n')
        sys.stderr.flush()
    except Exception:
        pass


def ai_status(cfg):
    provider = str(cfg.get('ai_provider') or '').strip().lower()
    has_key = bool(_clean_secret(cfg.get('gemini_api_key')))
    if not provider and has_key:
        provider = 'gemini'
    return {'provider': provider or '(없음)', 'has_gemini_key': has_key,
            'model': str(cfg.get('gemini_model') or DEFAULT_GEMINI_MODEL)}



INTENT_GUIDE = {
    'concept': '질문 의도는 개념 설명이다. 개념 정의 -> 성경 근거 -> 핵심 내용 -> 왜 중요한가 -> 흔한 오해와 구분점 -> 정리 순서로 자세히 설명하라. 자료가 부족한 항목은 [보완]으로 표시해 채워라.',
    'bible': '질문 의도는 성경 본문 확인이다. 자료에 나온 성경 책·장·절과 그 구절의 의미를 먼저 자세히 밝히고, 확실하지 않은 구절은 지어내지 마라. 자료에 없으면 [보완]으로 표시하라. 이어서 그 본문이 말하는 핵심 내용을 항목으로 정리하라.',
    'practice': '질문 의도는 실천·생활 질문이다. 단정적인 명령으로 답하지 마라. ■ 성경 원칙: 자료와 일반 신학 지식에서 성경 원칙과 구절을 정리, ■ 자료의 견해: 견해가 갈리면 구분해 제시, ■ 판단할 때 고려할 점: 고려할 점을 항목으로 정리, ■ 정리 순서로 쓰라. 자료가 부족한 부분은 [보완]으로 표시해 답을 완성하고, 거부하지 마라.',
    'compare': '질문 의도는 비교다. 두 개념을 각각 정의한 뒤 공통점과 차이점을 항목으로 구분해 자세히 설명하라.',
    'general': '질문에 직접 답하는 순서로, 소제목을 나눠 자세히 설명하라.',
}

def build_prompt(question, results, intent="general", prev_question=""):
    passages = []
    total = 0
    for i, r in enumerate(results[:MAX_PASSAGES], 1):
        text = (r.get('preview') or '').strip()
        for extra in (r.get('more') or [])[:2]:
            text = (text + ' ' + extra.strip()).strip()
        text = text[:MAX_PASSAGE_CHARS]
        if len(text) < 50:
            continue
        passages.append((i, r.get('title', ''), text))
        total += len(text)
    # v18: 근거가 부족해도 거부하지 않는다. 근거 수준을 정해 프롬프트에 알린다.
    if len(passages) >= 3 and total >= 900:
        basis = '자료 근거 설명'
        basis_note = '관련 자료가 충분하다. 자료를 우선 근거로 설명하라.'
    elif passages:
        basis = '자료가 적어 일반 신학 지식으로 보완한 설명'
        basis_note = ('관련 자료가 적다. 자료를 먼저 쓰고 부족한 부분은 '
                      '일반 신학 지식으로 보완하되 [보완]으로 표시하라.')
    else:
        basis = '자료가 없어 일반 신학 지식으로 보완한 설명'
        basis_note = ('관련 자료를 찾지 못했다. 복음주의 개신교의 일반 '
                      '신학 지식으로 답하되, 전체가 보완임을 전제로 '
                      '문단마다 [보완]으로 표시하라.')
    lines = []
    if prev_question:
        lines.append(f'[이전 질문] {prev_question}')
    lines += [f'[질문] {question}', '', '[자료]']
    for i, title, text in passages:
        lines.append(f'[{i}] 출처: {title}')
        lines.append(text)
        lines.append('')
    if not passages:
        lines.append('(관련 자료 없음)')
        lines.append('')
    lines.append('[근거 수준] ' + basis + '. ' + basis_note)
    lines.append('[지시] 위 자료를 우선 근거로, 규칙에 따라 한국어로 설명하라. '
                 '자료가 부족하면 거부하지 말고 [보완] 표시와 함께 답을 완성하라. '
                 + INTENT_GUIDE.get(intent, INTENT_GUIDE['general']))
    sources = [{'n': i, 'title': title} for i, title, _ in passages]
    return '\n'.join(lines), sources, basis


def _post_json(url, payload, headers, timeout=60):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json', **headers}, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _http_error_message(code, provider_name):
    if code == 429:
        return (f'AI 무료 한도를 넘었습니다. 잠시 뒤 다시 시도해 주세요. '
                f'({provider_name} 오류 429)')
    if code in (400, 401, 403):
        return (f'AI 키가 올바르지 않거나 사용 권한이 없습니다. '
                f'config.json의 키를 확인해 주세요. ({provider_name} 오류 {code})')
    if code == 404:
        return f'AI 모델을 찾을 수 없습니다. ({provider_name} 오류 404)'
    if code == 503:
        return (f'AI 서버가 붐비고 있습니다(모델 과부하). 다른 모델로도 '
                f'시도했지만 지금은 응답하지 않습니다. 잠시 뒤 다시 '
                f'검색해 주세요. 아래 근거 자료는 그대로 보실 수 있습니다. '
                f'({provider_name} 오류 503)')
    if code >= 500:
        return (f'AI 서버 오류입니다. 다른 모델로도 시도했지만 실패했습니다. '
                f'잠시 뒤 다시 시도해 주세요. ({provider_name} 오류 {code})')
    return f'AI 호출에 실패했습니다. ({provider_name} 오류 {code})'


def _raise_for_http(e, provider_name):
    detail = ''
    try:
        body = e.read().decode('utf-8', 'replace')[:500]
        parsed = json.loads(body)
        err = parsed.get('error') or {}
        detail = str(err.get('status') or err.get('message') or '')[:200]
    except Exception:
        pass
    raise ExplainError(_http_error_message(e.code, provider_name),
                       detail=f'HTTP {e.code} {detail}'.strip())


def _conn_error_message(e):
    """연결 실패 원인을 구분해 안내한다 (키·한도 오류와 구분)."""
    reason = getattr(e, 'reason', e)
    name = type(reason).__name__
    text = str(reason)
    if isinstance(e, TimeoutError) or 'timed out' in text.lower() \
            or name in ('TimeoutError', 'timeout'):
        return ('AI 응답이 너무 오래 걸려 시간 초과됐습니다. '
                '잠시 뒤 다시 시도해 주세요.', f'시간 초과 ({name})')
    if 'SSL' in name or 'certificate' in text.lower() or 'ssl' in text.lower():
        return ('AI 서버와 보안 연결(SSL)에 실패했습니다. 백신·방화벽이 '
                '연결을 막고 있지 않은지 확인해 주세요.',
                f'SSL 오류 ({name}: {text[:120]})')
    if 'getaddrinfo' in text or 'Name or service' in text \
            or 'nodename' in text:
        return ('AI 서버 주소를 찾지 못했습니다(DNS). 인터넷 연결을 '
                '확인해 주세요.', f'DNS 오류 ({name}: {text[:120]})')
    return ('AI 서버에 연결하지 못했습니다. 인터넷 연결과 백신·방화벽 '
            '차단 여부를 확인해 주세요.',
            f'연결 오류 ({name}: {text[:120]})')



def _retry_after_seconds(e):
    """서버가 Retry-After를 알려주면 그만큼 기다린다 (없으면 0)."""
    try:
        value = e.headers.get('Retry-After') if e.headers else None
        return max(0, int(float(value))) if value else 0
    except Exception:
        return 0

def call_gemini(cfg, prompt):
    key = _clean_secret(cfg.get('gemini_api_key'))
    if not key:
        raise ExplainError(
            'AI 설명이 꺼져 있습니다. config.json에 gemini_api_key가 없습니다.',
            status='disabled')
    model = str(cfg.get('gemini_model') or DEFAULT_GEMINI_MODEL).strip()
    # AQ. 형식(새 인증 키)과 AIza 형식 모두 x-goog-api-key 헤더로 보낸다.
    # 엔드포인트·모델명은 공식 문서 기준(2026-12-23 확인):
    # generativelanguage.googleapis.com/v1beta/models/{model}:generateContent
    # 503(모델 과부하)이면 다른 무료 모델로 바꿔가며 재시도한다.
    # 무료 티어 모델: 3.8 Flash / 3.6 Flash / 3.5 Flash-Lite / 3.1 Flash-Lite
    models = []
    for m in [model] + GEMINI_FALLBACK_MODELS:
        if m and m not in models:
            models.append(m)
    # 시도 순서: 각 모델 한 번씩, 전부 붐비면 가벼운 모델로 한 번 더.
    attempts = models + [m for m in GEMINI_FALLBACK_MODELS[-2:]
                         if m in models]
    waits = [2, 3, 5, 8, 8]  # 시도 사이 대기(초)
    deadline = time.monotonic() + GEMINI_TOTAL_TIMEOUT
    last_error = None
    for i, m in enumerate(attempts):
        remaining = deadline - time.monotonic()
        if remaining <= 3:
            _log('AI 재시도 전체 시간 상한에 도달해 중단합니다.')
            break
        url = (f'https://generativelanguage.googleapis.com/v1beta/models/'
               f'{m}:generateContent')
        try:
            data = _post_json(url, {
                'systemInstruction': {'parts': [{'text': SYSTEM_PROMPT}]},
                'contents': [{'role': 'user',
                              'parts': [{'text': prompt}]}],
                'generationConfig': {'temperature': 0.2,
                                     'maxOutputTokens': 2400},
            }, {'x-goog-api-key': key,
                'User-Agent': 'chungmu-chatbot/18'},
                timeout=max(5, min(35, int(remaining))))
        except urllib.error.HTTPError as e:
            if e.code in (404, 429, 500, 502, 503, 504):
                try:
                    _raise_for_http(e, 'Gemini')
                except ExplainError as err:
                    last_error = err
                _log(f'모델 {m} 호출 실패({last_error.detail}) '
                     f'{i + 1}/{len(attempts)}차')
                if i + 1 < len(attempts):
                    wait = waits[min(i, len(waits) - 1)]
                    if e.code == 404:
                        wait = 0  # 모델 없음은 기다릴 필요 없이 다음 모델로
                    retry_after = _retry_after_seconds(e)
                    if retry_after:
                        wait = max(wait, min(retry_after, 15))
                    if wait:
                        time.sleep(min(wait, max(0, deadline
                                                 - time.monotonic() - 3)))
                    continue
                break
            _raise_for_http(e, 'Gemini')
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            message, detail = _conn_error_message(e)
            last_error = ExplainError(message, detail=detail)
            _log(f'모델 {m} 연결 실패 {i + 1}/{len(attempts)}차({detail})')
            if i + 1 < len(attempts):
                time.sleep(min(waits[min(i, len(waits) - 1)],
                               max(0, deadline - time.monotonic() - 3)))
                continue
            break
        candidates = data.get('candidates') or []
        parts = (candidates[0].get('content', {}).get('parts', [])
                 if candidates else [])
        text = ''.join(p.get('text', '') for p in parts).strip()
        if text:
            if i:
                _log(f'모델 {m}로 설명 생성 성공 ({i + 1}차 시도)')
            return text
        finish = candidates[0].get('finishReason', '') if candidates else ''
        last_error = ExplainError(
            'AI가 빈 응답을 돌려줬습니다. 다시 시도해 주세요.',
            detail=f'finishReason={finish}' if finish else '빈 응답')
        _log(f'모델 {m} 빈 응답 {i + 1}/{len(attempts)}차')
        if i + 1 >= len(attempts):
            break
    if last_error:
        raise last_error
    raise ExplainError('AI 호출에 실패했습니다.')


def call_workers(cfg, prompt):
    account = _clean_secret(cfg.get('cloudflare_account_id'))
    token = _clean_secret(cfg.get('cloudflare_api_token'))
    if not account or not token:
        raise ExplainError(
            'AI 설명이 꺼져 있습니다. Cloudflare 계정 정보가 없습니다.',
            status='disabled')
    model = str(cfg.get('workers_ai_model')
                or '@cf/meta/llama-3.1-8b-instruct-fp8-fast').strip()
    url = f'https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}'
    try:
        data = _post_json(url, {
            'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                         {'role': 'user', 'content': prompt}],
            'temperature': 0.2, 'max_tokens': 2400,
        }, {'Authorization': f'Bearer {token}'})
    except urllib.error.HTTPError as e:
        _raise_for_http(e, 'Workers AI')
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ExplainError(
            'AI 서버에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.',
            detail=type(e).__name__)
    text = str((data.get('result') or {}).get('response') or '').strip()
    if not text:
        raise ExplainError('AI가 빈 응답을 돌려줬습니다. 다시 시도해 주세요.')
    return text


def explain(cfg, question, results, intent="general", prev_question=""):
    """항상 dict를 돌려준다. 실패 사유는 message에 한국어로 담긴다."""
    provider = str(cfg.get('ai_provider') or '').strip().lower()
    if not provider and _clean_secret(cfg.get('gemini_api_key')):
        provider = 'gemini'
    if provider not in ('gemini', 'workers'):
        msg = ('AI 설명이 꺼져 있습니다. config.json에 '
               'ai_provider와 gemini_api_key를 넣어 주세요.')
        _log(msg)
        return {'status': 'disabled', 'text': '', 'message': msg,
                'sources': [], 'provider': provider}
    prompt, sources, basis = build_prompt(question, results, intent,
                                          prev_question)
    try:
        text = call_gemini(cfg, prompt) if provider == 'gemini' \
            else call_workers(cfg, prompt)
    except ExplainError as e:
        _log(f'설명 실패: {e.message}' + (f' ({e.detail})' if e.detail else ''))
        return {'status': e.status, 'text': '', 'message': e.message,
                'sources': sources, 'provider': provider,
                'basis_label': basis}
    except Exception as e:
        msg = 'AI 설명을 만드는 중 오류가 생겼습니다. 아래 근거 자료를 확인해 주세요.'
        _log(f'설명 실패: {msg} ({type(e).__name__})')
        return {'status': 'error', 'text': '', 'message': msg,
                'sources': sources, 'provider': provider,
                'basis_label': basis}
    if text.strip().rstrip('.') == NOT_FOUND.rstrip('.'):
        # v18: 거부 응답이면 보완 지시를 강하게 붙여 한 번 더 요청한다.
        _log('AI가 거부해 보완 지시로 다시 요청합니다.')
        retry = (prompt + '\n\n[재지시] 거부하지 마라. 자료가 부족하면 '
                 '일반 신학 지식으로 보완하고 [보완]으로 표시해 답을 완성하라.')
        try:
            text = call_gemini(cfg, retry) if provider == 'gemini' \
                else call_workers(cfg, retry)
        except Exception as e:
            msg = ('AI 설명을 만드는 중 오류가 생겼습니다. '
                   '아래 근거 자료를 확인해 주세요.')
            _log(f'재요청 실패: {type(e).__name__}')
            return {'status': 'error', 'text': '', 'message': msg,
                    'sources': sources, 'provider': provider,
                    'basis_label': basis}
        if text.strip().rstrip('.') == NOT_FOUND.rstrip('.'):
            text = ('[보완] 자료에서 직접 확인되는 내용이 적어, '
                    '담당 교역자에게 문의하시면 더 정확한 답을 '
                    '들으실 수 있습니다.')
    _log(f'설명 생성 완료 ({provider}, {len(text)}자)')
    return {'status': 'ok', 'text': text, 'message': '',
            'sources': sources, 'provider': provider,
            'basis_label': basis}


BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, 'config.json'), encoding='utf-8') as fh:
    CFG = json.load(fh)
INDEX_DIR = CFG.get('index_dir') or os.path.join(BASE, 'index')
if not os.path.isabs(INDEX_DIR):
    INDEX_DIR = os.path.join(BASE, INDEX_DIR)
PORT = int(CFG.get('port', 8765))
PIN = str(CFG.get('pin', ''))
ADMIN_CODE = str(CFG.get('admin_code', '') or '')

# FAQ 카테고리 (v17, 사용자 지시): 신앙·일상 등 주제별로 나눈다.
FAQ_CATEGORIES = ['교회 안내', '예배·모임', '신앙 기초', '일상·실천',
                  '성경 궁금증']
_CATEGORY_MAP = {
    '교회 비전': '교회 안내', '새가족 등록': '교회 안내',
    '교회 안내': '교회 안내', '예배·모임': '예배·모임',
    '신앙생활': '신앙 기초', '신앙적인 궁금증': '신앙 기초',
    '기독교적 변증': '신앙 기초', '신앙 기초': '신앙 기초',
    '일상·실천': '일상·실천', '실천·생활': '일상·실천',
    '성경 용어·지명·문화': '성경 궁금증', '성경 궁금증': '성경 궁금증',
}


def _norm_category(value):
    return _CATEGORY_MAP.get(str(value or '').strip(), '신앙 기초')


with open(os.path.join(BASE, 'data', 'faq.json'), encoding='utf-8') as fh:
    _BASE_FAQ = [dict(i, category=_norm_category(i.get('category')))
                 for i in json.load(fh)['items']
                 if i.get('grade') == 'public']

# 자주 나올 실천·생활 질문 FAQ (v16, 사용자 결정):
# 교역자 검수 전이라 답변을 지어내지 않고 '답변 대기중입니다'로 표시한다.
# v17부터는 관리자 화면(/admin)에서 답변을 입력하면 즉시 공개된다.
PENDING_FAQ_QUESTIONS = [
    '시험기간에 교회 나가야 하나요?',
    '주일에 일해도 되나요?',
    '술을 마셔도 되나요?',
    '담배를 피워도 되나요?',
    '게임을 많이 해도 괜찮나요?',
    '연애는 어떻게 해야 하나요?',
    '직장 회식에서 술을 권하면 어떻게 해야 하나요?',
    '헌금은 얼마나 해야 하나요?',
    '명절 제사에 참여해도 되나요?',
    '학교에서 신앙을 어떻게 지켜야 하나요?',
]

# 교역자 입력 답변 저장 파일 (v17). 업데이트해도 건드리지 않는다.
ADMIN_FAQ_PATH = os.path.join(BASE, 'data', 'faq_admin.json')
FAQ_LOCK = threading.Lock()


def _load_admin_store():
    try:
        with open(ADMIN_FAQ_PATH, encoding='utf-8') as fh:
            store = json.load(fh)
        return {'items': store.get('items') or [],
                'deleted': store.get('deleted') or []}
    except Exception:
        return {'items': [], 'deleted': []}


def _save_admin_store(store):
    os.makedirs(os.path.dirname(ADMIN_FAQ_PATH), exist_ok=True)
    tmp = ADMIN_FAQ_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(store, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, ADMIN_FAQ_PATH)


def build_faq():
    """기본 FAQ + 답변 대기중 + 교역자 입력 답변을 합친다 (v17)."""
    items = [dict(i) for i in _BASE_FAQ]
    known = {i.get('question') for i in items}
    for q in PENDING_FAQ_QUESTIONS:
        if q not in known:
            items.append({
                'question': q,
                'answer': '답변 대기중입니다. 담당 교역자 검수 후 '
                          '답변이 공개됩니다.',
                'source': '답변 대기중 (교역자 검수 전)',
                'category': '일상·실천',
                'grade': 'public', 'pending': True})
    store = _load_admin_store()
    deleted = set(store['deleted'])
    items = [i for i in items if i.get('question') not in deleted]
    by_q = {i.get('question'): i for i in items}
    for entry in store['items']:
        q = str(entry.get('question') or '').strip()
        if not q or q in deleted:
            continue
        item = {'question': q,
                'answer': str(entry.get('answer') or '').strip(),
                'source': str(entry.get('source')
                              or '담당 교역자 답변').strip(),
                'category': _norm_category(entry.get('category')),
                'grade': 'public', 'pending': False}
        if q in by_q:
            by_q[q].update(item)  # 답변 대기중 해제·즉시 공개
        else:
            items.append(item)
            by_q[q] = item
    return items


FAQ = build_faq()


def admin_ready():
    """관리자 코드가 안전하게 설정됐는지 (값은 노출하지 않는다)."""
    return len(ADMIN_CODE) >= 8 and ADMIN_CODE != PIN


SEARCHER = Searcher(INDEX_DIR)


PAGE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>충무교회 챗봇 (테스트 v18)</title>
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
.cat-head{display:flex;justify-content:space-between;align-items:center;width:100%;text-align:left;background:#eef4f2;border:1px solid var(--line);border-radius:14px;margin:16px 0 0;padding:13px 18px;font-size:17px;font-weight:800;color:var(--teal-d);cursor:pointer;font-family:inherit}.cat-head .chev{transition:transform .2s}.cat-head.open .chev{transform:rotate(180deg)}.cat-body{display:none;padding:2px 0 8px}.cat-body.show{display:block}.cat-count{background:#fff;border:1px solid var(--line);border-radius:999px;padding:1px 10px;font-size:12.5px;font-weight:700;color:var(--muted)}.pending-badge{background:#fdf6e7;border:1px solid #ecd9a8;color:#8a6d1f;font-size:12px;font-weight:700;border-radius:999px;padding:2px 9px;margin-left:8px;white-space:nowrap}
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
.explain .body{white-space:pre-line;line-height:1.78;font-size:16px}
.explain .body h4{margin:18px 0 6px;color:var(--teal-d);font-size:16.5px;border-left:5px solid var(--gold);padding-left:9px;line-height:1.4}
.explain .body h4:first-child{margin-top:2px}
.explain .body strong{color:var(--teal-d)}
.explain .src-ref{display:inline-block;background:#eef4f2;color:var(--teal-d);border:1px solid var(--line);border-radius:999px;padding:0 7px;margin:0 1px;font-size:12.5px;font-weight:700;vertical-align:1px}
.notice{background:#fdf6e7;border:1px solid #ecd9a8;border-radius:14px;padding:16px 18px;margin:14px 0}
.loading{text-align:center;color:var(--muted);padding:22px}
.spinner{width:34px;height:34px;border:4px solid var(--line);border-top-color:var(--teal);border-radius:50%;margin:0 auto 10px;animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
footer{text-align:center;color:var(--muted);font-size:13px;margin-top:36px}
@media(max-width:560px){header h1{font-size:25px}.row{flex-direction:column}#pin,#q,.go{width:100%}}
</style></head><body><div class="wrap">
<header><div class="church">CHUNGMU CHURCH · 테스트 v18</div><h1>충무교회 챗봇</h1>
<p>복음으로 사람을 살리고 키우고 고치는 생명공동체</p>
<div class="flow"><span class="step">질문하기</span><span class="arrow">→</span><span class="step">자료에서 찾기</span><span class="arrow">→</span><span class="step">출처와 함께 확인</span></div></header>
<h2>자주 묻는 질문</h2><p class="sub">주제(카테고리)를 누르면 질문이 펼쳐지고, 질문을 누르면 답이 나옵니다.</p><div id="faq"></div>
<h2>성도 전용 자료 검색</h2><p class="sub">PIN을 입력한 성도만 자료 검색을 사용할 수 있습니다. 검색 결과는 자료 문단과 출처를 함께 보여줍니다.</p>
<div class="search-box"><div class="row">
<input id="pin" type="password" placeholder="PIN" inputmode="numeric">
<input id="q" placeholder="궁금한 내용을 입력하세요 (예: 성육신)">
<button class="go" onclick="go()">검색</button></div></div>
<div id="out"></div>
<footer>충무교회 챗봇 테스트 v18 · 답변은 교회 자료를 우선 근거로 하며, 자료가 부족하면 일반 신학 지식으로 보완해 표시합니다</footer>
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
function renderExplain(text,terms){
var html=highlight(esc(text),terms);
// 소제목 (■ 개념 정의) 을 제목으로
html=html.replace(/^■\s*(.+)$/gm,'<h4>$1</h4>');
// **핵심어** 강조
html=html.replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>');
// 출처 번호 [1] 칩
html=html.replace(/\[(\d{1,2})\]/g,'<span class="src-ref">[$1]</span>');
// 성경 구절 참조 강조
html=html.replace(/([가-힣]{1,4}\s?\d{1,3}:\d{1,3}(?:[-~]\d{1,3})?)/g,'<span class="ref">$1</span>');
// 항목 시작의 '- ' 를 가운뎃점으로
html=html.replace(/^-\s+/gm,'· ');
return html;}
function keyInfo(answer){
var found=[],re=/(오전\s?\d{1,2}:\d{2}|오후\s?\d{1,2}:\d{2}|\d{2,3}-\d{3,4}-\d{4}|\d+층\s?[가-힣]+|매주일[^,.]*|매월[^,.]*)/g,m;
while((m=re.exec(answer))&&found.length<6){if(found.indexOf(m[1])<0)found.push(m[1]);}
return found.length?'<div class="keyinfo">'+found.map(function(x){return '<span>'+esc(x)+'</span>';}).join('')+'</div>':'';}
fetch('/api/faq').then(r=>r.json()).then(d=>{const el=document.getElementById('faq');
(d.categories||[]).forEach(function(cat){
const items=d.items.filter(function(i){return i.category===cat;});
if(!items.length)return;
const head=document.createElement('button');head.className='cat-head';
head.setAttribute('aria-expanded','false');
head.innerHTML='<span>'+esc(cat)+' <span class="cat-count">'+items.length+'개</span></span><span class="chev">▾</span>';
const body=document.createElement('div');body.className='cat-body';
head.onclick=()=>{const open=body.classList.toggle('show');
head.classList.toggle('open',open);
head.setAttribute('aria-expanded',open?'true':'false');};
el.appendChild(head);el.appendChild(body);
items.forEach(i=>{const b=document.createElement('button');b.className='faq-q';
b.setAttribute('aria-expanded','false');
b.innerHTML='<span>'+esc(i.question)+(i.pending?'<span class="pending-badge">답변 대기중</span>':'')+'</span><span class="chev">▾</span>';
const a=document.createElement('div');a.className='ans';
a.innerHTML=esc(i.answer)+keyInfo(i.answer)+'<br><span class="src">출처 · '+esc(i.source)+'</span>';
b.onclick=()=>{const open=a.classList.toggle('show');
b.classList.toggle('open',open);
b.setAttribute('aria-expanded',open?'true':'false');};
body.appendChild(b);body.appendChild(a);});});});
function toggleMore(btn){var body=btn.nextElementSibling;
var open=body.classList.toggle('show');
btn.textContent=open?'접기 ▴':'더 보기 ▾';
btn.setAttribute('aria-expanded',open?'true':'false');}
document.getElementById('q').addEventListener('keydown',e=>{if(e.key==='Enter')go();});
var lastQ='',lastTerms=[];
function go(){const out=document.getElementById('out');
out.innerHTML='<div class="loading"><div class="spinner"></div>자료에서 찾고 설명을 만들고 있습니다. 조금 걸릴 수 있습니다...</div>';
fetch('/api/search',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({q:document.getElementById('q').value,pin:document.getElementById('pin').value,prev_q:lastQ,prev_terms:lastTerms})})
.then(async r=>{const d=await r.json();
if(!r.ok){out.innerHTML='<div class="notice">'+esc(d.error)+'</div>';return;}
lastQ=document.getElementById('q').value;lastTerms=d.terms||[];
var ex='';
if(d.explanation&&d.explanation.text){ex='<div class="explain"><h3>'+esc(d.explanation.basis_label||'자료 근거 설명')+'</h3><div class="body">'+renderExplain(d.explanation.text,d.terms)+'</div>'+
(d.explanation.sources&&d.explanation.sources.length?'<div class="keyinfo">'+d.explanation.sources.map(function(s){return '<span>['+s.n+'] '+esc(s.title)+'</span>';}).join('')+'</div>':'')+'</div>';}
else if(d.explanation&&d.explanation.message){ex='<div class="notice"><b>설명 안내:</b> '+esc(d.explanation.message)+'</div>';}
out.innerHTML=ex+'<p class="sub">근거 자료 '+d.results.length+'건'+(d.results.length<3?' (관련 자료가 적어 있는 만큼만 보여드립니다)':'')+' · 핵심어: '+esc((d.terms||[]).join(', '))+'</p>'+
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


ADMIN_PAGE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>충무교회 챗봇 교역자 답변 입력 (테스트 v18)</title>
<style>
body{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;background:#f3f6f5;color:#243447;margin:0;line-height:1.65}
.wrap{max-width:760px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:24px}h2{font-size:18px;margin:28px 0 8px}
.sub{color:#6b7a8d;font-size:14px}
.card{background:#fff;border:1px solid #dde6e3;border-radius:16px;padding:18px;margin:14px 0}
label{display:block;font-weight:700;margin:12px 0 4px}
input,select,textarea{width:100%;font-size:16px;padding:11px 13px;border:1px solid #dde6e3;border-radius:10px;font-family:inherit;box-sizing:border-box}
textarea{min-height:130px}
button{background:#1f7a72;color:#fff;border:0;border-radius:10px;padding:11px 22px;font-size:15px;font-weight:700;cursor:pointer;font-family:inherit}
button.sub-btn{background:#eef4f2;color:#155e57;border:1px solid #dde6e3}
button.del{background:#fdf0f0;color:#a63d3d;border:1px solid #f0d5d5}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px}
.item{border-top:1px solid #dde6e3;padding:12px 0}
.item:first-child{border-top:0}
.badge{background:#fdf6e7;border:1px solid #ecd9a8;color:#8a6d1f;font-size:12px;font-weight:700;border-radius:999px;padding:2px 9px;margin-left:6px}
.cat{color:#155e57;font-weight:700;font-size:13px}
#msg{white-space:pre-line}
</style></head><body><div class="wrap">
<h1>교역자 답변 입력</h1>
<p class="sub">관리자 코드를 넣으면 FAQ 질문에 답변을 입력·수정·삭제할 수 있습니다.
저장하면 챗봇 화면에 바로 공개되고, "답변 대기중" 표시가 사라집니다.
관리자 코드는 이 화면에만 입력하고, 다른 사람에게 알려주지 마세요.</p>
<div class="card">
<label for="code">관리자 코드</label>
<input id="code" type="password" autocomplete="off" placeholder="config.json에 정한 관리자 코드">
<div class="row"><button onclick="loadList()">질문 목록 불러오기</button></div>
<p id="msg" class="sub"></p>
</div>
<div class="card" id="edit-card" style="display:none">
<h2 style="margin-top:0">답변 입력·수정</h2>
<label for="q">질문</label><input id="q" placeholder="예: 시험기간에 교회 나가야 하나요?">
<label for="cat">카테고리</label>
<select id="cat"><option>교회 안내</option><option>예배·모임</option>
<option>신앙 기초</option><option selected>일상·실천</option>
<option>성경 궁금증</option></select>
<label for="a">답변</label><textarea id="a" placeholder="검수된 답변을 입력하세요"></textarea>
<label for="src">출처 (선택)</label><input id="src" placeholder="예: 담당 교역자 답변">
<div class="row"><button onclick="save()">저장하고 바로 공개</button>
<button class="sub-btn" onclick="clearForm()">새 질문 입력</button></div>
</div>
<div class="card" id="list-card" style="display:none">
<h2 style="margin-top:0">FAQ 질문 목록</h2><div id="list"></div>
</div>
</div>
<script>
function esc(t){var d=document.createElement('div');d.textContent=t==null?'':String(t);return d.innerHTML;}
function code(){return document.getElementById('code').value;}
function msg(t){document.getElementById('msg').textContent=t;}
function api(path,body){return fetch(path,{method:'POST',
headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
.then(async r=>{var d=await r.json();if(!r.ok)throw new Error(d.error||'오류');return d;});}
function loadList(){msg('불러오는 중입니다...');
api('/api/admin/list',{code:code()}).then(function(d){
msg('질문 '+d.items.length+'개를 불러왔습니다.');
document.getElementById('edit-card').style.display='block';
document.getElementById('list-card').style.display='block';
var el=document.getElementById('list');el.innerHTML='';
d.items.forEach(function(i){
var div=document.createElement('div');div.className='item';
div.innerHTML='<span class="cat">'+esc(i.category)+'</span><br><b>'+esc(i.question)+'</b>'+
(i.pending?'<span class="badge">답변 대기중</span>':'')+
'<div class="row"><button class="sub-btn">답변 입력·수정</button>'+
'<button class="del">삭제</button></div>';
var btns=div.querySelectorAll('button');
btns[0].onclick=function(){document.getElementById('q').value=i.question;
document.getElementById('cat').value=i.category;
document.getElementById('a').value=i.pending?'':i.answer;
document.getElementById('src').value=i.pending?'':(i.source||'');
window.scrollTo(0,0);};
btns[1].onclick=function(){if(!confirm('이 질문을 FAQ에서 삭제할까요?'))return;
api('/api/admin/faq',{code:code(),action:'delete',question:i.question})
.then(function(){msg('삭제했습니다. 챗봇 화면에도 바로 반영됩니다.');loadList();})
.catch(function(e){msg(e.message);});};
el.appendChild(div);});
}).catch(function(e){msg(e.message);});}
function clearForm(){['q','a','src'].forEach(function(id){
document.getElementById(id).value='';});}
function save(){var q=document.getElementById('q').value.trim();
var a=document.getElementById('a').value.trim();
if(!q||!a){msg('질문과 답변을 모두 입력해 주세요.');return;}
api('/api/admin/faq',{code:code(),action:'upsert',question:q,answer:a,
category:document.getElementById('cat').value,
source:document.getElementById('src').value.trim()})
.then(function(){msg('저장했습니다. 챗봇 화면에 바로 공개됩니다.');loadList();})
.catch(function(e){msg(e.message);});}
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
        elif self.path == '/admin':
            self._send(200, ADMIN_PAGE, 'text/html; charset=utf-8')
        elif self.path == '/api/faq':
            with FAQ_LOCK:
                items = list(FAQ)
            self._send(200, json.dumps(
                {'items': items, 'categories': FAQ_CATEGORIES},
                ensure_ascii=False))
        else:
            self._send(404, json.dumps({'error': 'not found'}, ensure_ascii=False))


    _admin_fails = {}

    def _check_admin(self, body):
        """관리자 코드 확인. 실패하면 (코드, 메시지)를 돌려준다."""
        if not admin_ready():
            return (403, '관리자 코드가 아직 설정되지 않았습니다. '
                         'config.json에 admin_code를 8자 이상으로 정하고 '
                         '(성도 PIN과 다르게) 서버를 다시 시작해 주세요.')
        ip = self.address_string()
        now = time.time()
        fails = [t for t in self._admin_fails.get(ip, [])
                 if now - t < 600]
        self._admin_fails[ip] = fails
        if len(fails) >= 10:
            return (429, '관리자 코드 시도가 너무 많습니다. '
                         '10분 뒤 다시 시도해 주세요.')
        given = str(body.get('code', '') or '')
        if not hmac.compare_digest(given, ADMIN_CODE):
            fails.append(now)
            return (403, '관리자 코드가 올바르지 않습니다.')
        return None

    def _admin(self, body):
        global FAQ
        err = self._check_admin(body)
        if err:
            return self._send(err[0], json.dumps(
                {'error': err[1]}, ensure_ascii=False))
        if self.path == '/api/admin/list':
            with FAQ_LOCK:
                items = list(FAQ)
            return self._send(200, json.dumps(
                {'items': items, 'categories': FAQ_CATEGORIES},
                ensure_ascii=False))
        action = str(body.get('action', '') or '')
        question = str(body.get('question', '') or '').strip()[:200]
        if not question:
            return self._send(400, json.dumps(
                {'error': '질문을 입력해 주세요.'}, ensure_ascii=False))
        with FAQ_LOCK:
            store = _load_admin_store()
            if action == 'delete':
                store['items'] = [i for i in store['items']
                                  if i.get('question') != question]
                if question not in store['deleted']:
                    store['deleted'].append(question)
            elif action == 'upsert':
                answer = str(body.get('answer', '') or '').strip()[:4000]
                if not answer:
                    return self._send(400, json.dumps(
                        {'error': '답변을 입력해 주세요.'},
                        ensure_ascii=False))
                store['deleted'] = [q for q in store['deleted']
                                    if q != question]
                store['items'] = [i for i in store['items']
                                  if i.get('question') != question]
                store['items'].append({
                    'question': question, 'answer': answer,
                    'category': _norm_category(body.get('category')),
                    'source': str(body.get('source', '') or '').strip()[:200]
                              or '담당 교역자 답변'})
            else:
                return self._send(400, json.dumps(
                    {'error': '알 수 없는 요청입니다.'}, ensure_ascii=False))
            _save_admin_store(store)
            FAQ = build_faq()  # 입력 즉시 공개·답변 대기중 해제
        self._send(200, json.dumps({'ok': True}, ensure_ascii=False))

    def do_POST(self):
        if self.path not in ('/api/search', '/api/admin/list',
                             '/api/admin/faq'):
            return self._send(404, json.dumps({'error': 'not found'}, ensure_ascii=False))
        try:
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        except Exception:
            return self._send(400, json.dumps({'error': '잘못된 요청입니다.'}, ensure_ascii=False))
        if self.path.startswith('/api/admin/'):
            return self._admin(body)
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
        intent = detect_intent(q)
        prev_q = str(body.get('prev_q', '')).strip()[:200]
        prev_terms = [str(x)[:30] for x in (body.get('prev_terms') or [])
                      if isinstance(x, str)][:5]
        try:
            results, terms, _total = SEARCHER.search(q, limit=8, prev_terms=prev_terms)
        except Exception as e:
            return self._send(500, json.dumps(
                {'error': f'검색 오류: {e} (인덱스 파일 위치를 확인하세요)'}, ensure_ascii=False))
        explanation = explain(CFG, q, results, intent, prev_q)
        self._send(200, json.dumps({'results': results, 'terms': terms,
                                    'explanation': explanation, 'intent': intent,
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
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
        sys.stderr.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    except Exception:
        pass
    _ensure_share_bats()
    with open(os.path.join(BASE, 'chatbot.pid'), 'w', encoding='utf-8') as fh:
        fh.write(str(os.getpid()))
    if PIN == '1234':
        print('경고: 기본 PIN(1234)입니다. config.json에서 PIN을 바꾸기 전에는 검색이 막힙니다.')
    missing = [f'shard-{i}.db' for i in range(4)
               if not os.path.exists(os.path.join(INDEX_DIR, f'shard-{i}.db'))]
    print(f'충무교회 챗봇 서버 시작: http://localhost:{PORT}')
    print(f'인덱스 폴더: {INDEX_DIR}')
    _ai = ai_status(CFG)
    print(f"AI 설명: provider={_ai['provider']}, "
          f"Gemini 키 {'있음' if _ai['has_gemini_key'] else '없음'}, "
          f"모델={_ai['model']}")
    if not _ai['has_gemini_key'] and _ai['provider'] == 'gemini':
        print('경고: gemini_api_key가 비어 있어 설명이 나오지 않습니다. '
              'config.json을 확인하세요.')
    print('교역자 답변 입력: ' + ('사용 가능 (/admin)' if admin_ready()
          else '관리자 코드 미설정 — config.json에 admin_code를 '
               '8자 이상, 성도 PIN과 다르게 정하세요'))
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

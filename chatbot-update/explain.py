#!/usr/bin/env python3
"""AI 설명 답변 모듈 (v18, 표준 라이브러리만 사용).

검색된 자료 문단을 우선 근거로 설명을 만들고, 자료가 부족하면
일반 신학 지식으로 보완하되 근거 수준과 [보완] 표시를 남긴다 (v18).
- 실패해도 조용히 사라지지 않는다. 항상 status와 한국어 message를 돌려준다.
  status: ok(설명 있음) / not_found(근거 부족) / disabled(키·설정 없음)
          / error(호출 오류·한도 초과 등)
- API 키 값은 화면·로그 어디에도 표시하지 않는다.
- 무료 한도 초과(429)·오류 시 유료로 자동 전환하지 않는다.
"""
import json
import sys
import time
import urllib.error
import urllib.request

NOT_FOUND = '자료에서 확인되지 않습니다.'
# 실천 질문에 검수된 답변이 없을 때 표시 (v16, 사용자 결정)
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

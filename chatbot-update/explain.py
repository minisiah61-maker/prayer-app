#!/usr/bin/env python3
"""AI 설명 답변 모듈 (v11 후보, 표준 라이브러리만 사용).

검색된 자료 문단만 근거로 개념 설명을 만든다.
- API 키가 없으면 None을 돌려주고, 서버는 기존 검색 결과만 보여준다.
- 무료 한도 초과(429)·오류 시에도 None -> 검색 결과만 표시 (유료 자동 전환 없음).
- 근거 문단이 부족하면 AI를 부르지 않고 "자료에서 확인되지 않습니다"를 돌려준다.

config.json 설정 예:
{
  "ai_provider": "gemini",            // "gemini" | "workers" | "" (끄기)
  "gemini_api_key": "",
  "gemini_model": "gemini-3.8-flash",
  "cloudflare_account_id": "",
  "cloudflare_api_token": "",
  "workers_ai_model": "@cf/meta/llama-3.1-8b-instruct-fp8-fast"
}
키는 사용자가 직접 발급받아 넣는다. 코드·저장소에 키를 넣지 않는다.
"""
import json
import urllib.error
import urllib.request

NOT_FOUND = '자료에서 확인되지 않습니다.'
MAX_PASSAGES = 5
MAX_PASSAGE_CHARS = 900
MIN_TOTAL_CHARS = 200  # 근거가 이보다 적으면 AI를 부르지 않는다

SYSTEM_PROMPT = """너는 충무교회 챗봇의 설명 도우미다. 아래 규칙을 반드시 지켜라.

1. 오직 [자료]에 주어진 문단만 근거로 답하라. 자료에 없는 내용은 네 지식으로 보충하지 마라.
2. 자료만으로 질문에 답할 수 없으면 다른 말 없이 정확히 이렇게만 답하라: 자료에서 확인되지 않습니다.
3. 답변 구조는 다음 순서를 기본으로 하라. 해당 내용이 자료에 없으면 그 항목은 생략하라.
   - 개념 정의: 질문한 개념이 무엇인지 한두 문장으로
   - 성경 근거: 자료에 나온 성경 구절과 그 의미
   - 핵심 내용: 자료가 말하는 핵심을 2~4개 항목으로
4. 각 문단이나 항목 끝에 근거 자료 번호를 [1], [2]처럼 표시하라.
5. 자료끼리 견해가 다르면 한쪽으로 단정하지 말고, 자료마다 어떻게 말하는지 구분해 밝혀라.
6. 한국어로, 성도가 이해하기 쉽게 쓰되 신학 용어는 자료의 표현을 그대로 쓰라.
7. 자료 문장을 길게 그대로 베끼지 말고 요약하라. 직접 인용은 짧게만 하라.
8. 이단·사이비 교리를 옹호하거나 그 주장을 사실처럼 전하지 마라. 자료가 비판하는 내용은 비판으로 전하라."""


def build_prompt(question, results):
    """질문과 검색 결과로 AI 입력 프롬프트를 만든다. 근거 부족 시 None."""
    passages = []
    total = 0
    for i, r in enumerate(results[:MAX_PASSAGES], 1):
        text = (r.get('preview') or '').strip()
        for extra in (r.get('more') or [])[:1]:
            text = (text + ' ' + extra.strip()).strip()
        text = text[:MAX_PASSAGE_CHARS]
        if len(text) < 50:
            continue
        passages.append((i, r.get('title', ''), text))
        total += len(text)
    if not passages or total < MIN_TOTAL_CHARS:
        return None, []
    lines = [f'[질문] {question}', '', '[자료]']
    for i, title, text in passages:
        lines.append(f'[{i}] 출처: {title}')
        lines.append(text)
        lines.append('')
    lines.append('[지시] 위 자료만 근거로, 규칙에 따라 한국어로 설명하라.')
    sources = [{'n': i, 'title': title} for i, title, _ in passages]
    return '\n'.join(lines), sources


def _post_json(url, payload, headers, timeout=30):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json', **headers}, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def call_gemini(cfg, prompt):
    key = str(cfg.get('gemini_api_key') or '').strip()
    if not key:
        return None
    model = str(cfg.get('gemini_model') or 'gemini-3.8-flash').strip()
    # AQ. 형식(새 인증 키)과 AIza 형식 모두 x-goog-api-key 헤더로 보낸다.
    # 주소(?key=) 방식은 AQ. 키에서 거부될 수 있어 쓰지 않는다.
    models = [model]
    if model != 'gemini-3.5-flash-lite':
        models.append('gemini-3.5-flash-lite')  # 무료 한도·모델 문제 시 예비
    data = None
    for m in models:
        url = (f'https://generativelanguage.googleapis.com/v1beta/models/'
               f'{m}:generateContent')
        try:
            data = _post_json(url, {
                'systemInstruction': {'parts': [{'text': SYSTEM_PROMPT}]},
                'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
                'generationConfig': {'temperature': 0.2, 'maxOutputTokens': 1200},
            }, {'x-goog-api-key': key})
            break
        except urllib.error.HTTPError as e:
            if e.code in (400, 403, 404, 429) and m != models[-1]:
                continue  # 예비 모델로 한 번만 더 시도 (유료 전환 아님)
            raise
    parts = (data.get('candidates') or [{}])[0].get('content', {}).get('parts', [])
    text = ''.join(p.get('text', '') for p in parts).strip()
    return text or None


def call_workers(cfg, prompt):
    account = str(cfg.get('cloudflare_account_id') or '').strip()
    token = str(cfg.get('cloudflare_api_token') or '').strip()
    if not account or not token:
        return None
    model = str(cfg.get('workers_ai_model')
                or '@cf/meta/llama-3.1-8b-instruct-fp8-fast').strip()
    url = f'https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}'
    data = _post_json(url, {
        'messages': [{'role': 'system', 'content': SYSTEM_PROMPT},
                     {'role': 'user', 'content': prompt}],
        'temperature': 0.2, 'max_tokens': 1200,
    }, {'Authorization': f'Bearer {token}'})
    text = str((data.get('result') or {}).get('response') or '').strip()
    return text or None


def explain(cfg, question, results):
    """설명 답변 dict 또는 None(키 없음·한도 초과·오류 -> 검색 결과만 표시)."""
    provider = str(cfg.get('ai_provider') or '').strip().lower()
    if not provider and str(cfg.get('gemini_api_key') or '').strip():
        provider = 'gemini'  # 키만 넣어도 동작하게 (구버전 config 호환)
    if provider not in ('gemini', 'workers'):
        return None
    prompt, sources = build_prompt(question, results)
    if prompt is None:
        return {'text': NOT_FOUND, 'sources': [], 'provider': provider}
    try:
        text = call_gemini(cfg, prompt) if provider == 'gemini' \
            else call_workers(cfg, prompt)
    except Exception:
        return None  # 429 한도 초과 포함: 유료 전환 없이 검색 결과만
    if not text:
        return None
    return {'text': text, 'sources': sources, 'provider': provider}

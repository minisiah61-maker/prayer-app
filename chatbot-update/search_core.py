#!/usr/bin/env python3
"""충무교회 챗봇 검색 코어 (로컬 테스트 서버와 윈도우 패키지 공용).

속도 개선 (2026-12-18 실측 기반):
- 기존 방식은 일치 문단 전체에 BM25 순위를 매겨(ORDER BY rank) 흔한
  핵심어(삼위일체 4만, 기도 49만, 하나님 485만 후보)에서 30~118초 걸렸다.
  병목은 순위 계산 시 문단 길이 정보를 무작위 위치에서 읽는 디스크 접근이다.
- 개선: 샤드별 후보 수를 먼저 세고(순차 스캔이라 빠름),
  후보가 적으면 기존처럼 정확히 순위를 매긴다.
  후보가 많으면 rowid 구간을 16개로 나눠 구간마다 일정 수만 표본으로 뽑아
  그 안에서 순위를 매긴다(층화 표본 재순위). 여기에 제목에 핵심어가 든
  문단(제목 일치 부분집합, 수가 적을 때만 정확 계산)을 합친다.
  표본 최고점과 정확 최고점의 차이가 작음을 실측으로 확인했다
  (십자가 샤드0: 표본 -7.75 vs 정확 -8.09, 시간 0.73초 vs 18.1초).
- 제목 가중치 bm25(f, 5.0, 1.0): 제목에 핵심어가 있는 문단을 우대해
  색인·목차성 문단이 상위에 오는 문제를 줄인다.
- 질문 결과 캐시(LRU 200개)와 시작 시 흔한 질문 워밍으로 반복 질문을
  즉시 답한다.
- '기도' 등 핵심어를 조사로 오인해 쪼개지 않기, 군더더기 말 제외,
  같은 내용 중복 제거, 미리보기 이미지 경로 제거를 포함한다
  (기존 로컬 테스트 서버에만 있던 수정을 공용 코어로 통합).
"""
import os, re, sqlite3, threading, time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

TOK = re.compile(r'[가-힣]+|[a-zA-Z][a-zA-Z0-9]*')
PARTICLES = ('에서는', '에서', '으로', '에게', '까지', '부터', '이나',
             '은', '는', '이', '가', '을', '를', '의', '에', '와', '과',
             '도', '만', '로', '나', '며')
ENDINGS = ('인가요', '입니까', '하시나요', '하나요', '뭔가요', '뭔가',
           '인가', '나요', '까요', '요')
STOP = {'무엇', '어떻게', '왜', '대해', '설명', '알려', '주세요', '인가', '인지',
        '무엇인가', '어떤', '있는', '있나', '인가요', '해줘', '궁금',
        '없', '때', '해야', '하', '봐야', '곳', '수', '것', '분', '누구',
        # 의문사 (v13): '성육신은 뭔가?'에서 '뭔'이 핵심어로 남아
        # AND 검색이 1건으로 좁혀지던 문제(2026-12-23 캡처) 방지
        '뭔', '뭐', '뭔가', '뭐가', '뭐야', '뭔지', '어째서', '언제',
        '어디', '얼마', '몇', '뜻', '의미', '정의', '개념',
        '뭐지', '뭐예', '뭐예요', '궁금해', '궁금합니다', '궁금해요',
        '알려줘', '알려주세', '알려주세요', '설명해줘', '설명해주세요',
        '여럿', '여럿이죠', '여럿인가', '여러', '이유', '까닭', '왜죠',
        '왜인가', '왜예요', '나뉘', '갈라', '다르죠', '다른가요',
        '나', '해', '예'}
# 조사처럼 보이는 글자로 끝나지만 그 자체가 핵심어인 말 (기도 -> 기 로 쪼개지면 안 됨)
KEEP = {'기도', '수도', '제도', '태도', '각도', '온도', '속도', '인도', '전도', '하나님',
        '칭의', '성화', '영화', '양자', '중생', '회개', '예정', '섭리'}

EXACT_MAX = 1500      # 샤드별 후보가 이 이하면 정확 순위 계산 (콜드 캐시에서 정확 계산이 비쌈을 실측)
TITLE_MAX = 20000     # 제목 일치 후보가 이 이하면 정확 계산해 합침
BUCKETS = 16          # 층화 표본 구간 수
SAMPLE_PER_SHARD = 1600
WARM_TERMS = ['삼위일체', '기도', '예수', '하나님', '성령', '천국', '구원',
              '믿음', '사랑', '교회', '부활', '십자가', '베들레헴', '칭의']

# 비본문 문단 제외 규칙 (v4): 인덱스 재생성 없이 검색 단계에서 거른다.
# 저작권 고지·이용 안내·서지 정보·이미지 경로만 있는 청크·빈 청크가
# 상위에 오던 문제(2026-12-23 '성육신' 캡처)를 막기 위함이다.
JUNK_PATTERNS = [
    r'DBpia', r'누리미디어', r'원저작자', r'저작권', r'Copyright\s*Information',
    r'구독계약', r'무단\s*(?:복제|전송|이용|사용)', r'비영리적으로만\s*이용',
    r'KCI\s*등재', r'학술연구정보서비스', r'RISS',
    r'본\s*자료는.*(?:제공|배포)', r'이용\s*약관', r'개인정보\s*처리방침',
    r'\d[\d,]*\s*원\b.*\d[\d,]*\s*원',  # 가격 목록(광고·도서 목록)
]
JUNK_RE = re.compile('|'.join(JUNK_PATTERNS), re.I)
IMG_PATH_RE = re.compile(
    r'!?\[[^\]]*\]\([^)]*\)'                      # 마크다운 이미지/링크
    r'|\S*page_\d+_(?:picture|table|image)_\d+\.\w+'  # page_0263_table_04.jpg 류
    r'|\S+\.(?:jpe?g|png|gif|webp|bmp|svg)\b'      # 이미지 파일 경로
    r'|https?://\S+', re.I)


# 이단·사이비 관련 자료 제외 규칙 (v13):
# 개념 설명 질문("성육신은 무엇인가?")의 근거로 이단 비판·이단 교리
# 문단이 올라오면 편협한 인상을 준다는 사용자 지적(2026-12-23) 대응.
# 예장통합 총회 지정 이단·사이비 및 현대종교 기준에서 거론되는 단체·인물
# 키워드로 거른다. 단, 질문 자체가 이단 관련이면(예: "신천지가 뭐야")
# 제외하지 않는다.
HERESY_NAMES = (
    '다락방전도운동', '다락방', '류광수', '김기동', '베뢰아', '마귀론',
    '신천지', '이만희', '통일교', '문선명', '여호와의증인', '여호와의 증인',
    '몰몬', '후기성도', '안상홍', '하나님의교회', '정명석', '구원파',
    '박옥수', '기쁜소식선교회', '이재록', '만민중앙', '김계화', '할렐루야기도원',
    '지방교회', '워치만니', '안식교', '제칠일안식일', '크리스천사이언스',
    '여호와새일교', '박태선', '전도관', '천부교', '승리제단', '조희성',
)
HERESY_GENERIC = ('이단', '사이비', '이단성', '이단시비', '이단논쟁')


def is_heresy_related(title, preview):
    """이단 비판·이단 교리 문단으로 보이면 True."""
    text = (title or '') + ' ' + (preview or '')
    if any(name in text for name in HERESY_NAMES):
        return True
    # 제목에 이단·사이비가 있으면 그 주제 자료로 본다.
    if any(g in (title or '') for g in HERESY_GENERIC):
        return True
    # 본문에 이단 관련 표현이 반복되면 이단 논쟁 문단으로 본다.
    return sum(text.count(g) for g in HERESY_GENERIC) >= 2


def query_is_heresy_topic(q):
    return any(name in q for name in HERESY_NAMES) or \
        any(g in q for g in HERESY_GENERIC)


def clean_preview(text):
    text = IMG_PATH_RE.sub(' ', text or '')
    text = re.sub(r'[#>*_`~|]+', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


SENT_END = re.compile(r'[.!?…。]\s|다\.\s|요\.\s|음\.\s|함\.\s')


def sentence_trim(text, truncated=False):
    """문장 중간에서 시작·끝나지 않게 문장 단위로 다듬는다.

    청크가 800자 단위로 쪼개져 문장 중간에서 시작할 수 있고, 미리보기는
    300자에서 끊긴다. 앞부분의 잘린 문장은 첫 문장 경계까지 버리고,
    뒷부분은 마지막 문장 경계에서 끊는다. 단, 핵심어가 사라지거나
    너무 짧아지면 원문을 유지한다.
    """
    if not text:
        return text
    # 앞: 첫 글자가 문장 시작처럼 보이지 않으면(소문자·조사 등으로 시작)
    # 첫 문장 경계까지 버린다. 경계가 120자 안에 있을 때만.
    if not re.match(r'^[가-힣A-Z0-9"“\'‘(\[]', text) or \
            re.match(r'^(?:은|는|이|가|을|를|의|에|와|과|도|로|며|고|서|하여|하며)\s', text):
        m = SENT_END.search(text[:140])
        if m and len(text) - m.end() >= 80:
            text = text[m.end():].lstrip()
    # 뒤: 잘린 문장이면 마지막 문장 경계에서 끊는다 (90자 이상 남을 때만).
    # v7: 기준을 150자에서 낮춰, 짧은 문단도 문장 중간에서 끝나지 않게 한다.
    if truncated:
        ends = [m.end() for m in SENT_END.finditer(text)]
        ends = [e for e in ends if e >= 90]
        if ends and ends[-1] < len(text):
            text = text[:ends[-1]].rstrip()
    # 꼬리에 붙은 쪽수·각주 표기는 본문이 아니므로 제거한다 (예: "...있다. 82",
    # "...이다」 (p.193) (본교 대화원 졸업 강도사)").
    text = re.sub(r'\s*\(p\.\s*\d+\)\s*(?:\([^)]{0,40}\))?\s*$', '', text)
    text = re.sub(r'([.!?…。」”])\s+\d{1,4}\s*$', r'\1', text)
    text = re.sub(r'([.!?…。」”])\s+\d{1,3}\.\s*$', r'\1', text)
    return text.rstrip()


def is_junk(preview, terms=None):
    """본문으로 볼 수 없는 문단이면 True."""
    if len(preview) < 50:            # 빈 카드·이미지 경로만 남은 청크
        return True
    if JUNK_RE.search(preview):      # 저작권 고지·이용 안내
        return True
    hangul = len(re.findall(r'[가-힣]', preview))
    if hangul < 20:                  # 각주 원문·서지 정보 등 한국어 본문이 없는 청크
        return True
    letters = len(re.findall(r'[가-힣a-zA-Z\u0370-\u03ff\u0590-\u05ff]', preview))
    if letters and hangul / letters < 0.35:   # 헬라어 각주 등 비한국어 비중이 큰 청크
        return True
    if preview.count('.....') >= 2:  # 목차
        return True
    if re.search(r'-{10,}', preview):  # 구분선만 있는 청크
        return True
    if len(re.findall(r'\d+-\d+', preview)) >= 4 and hangul < 80:  # 색인(쪽수 나열)
        return True
    # 각주·참고문헌 문단: 번호 각주로 시작하거나 서지 표기가 여럿
    if re.match(r'^\d{1,3}\)\s', preview):  # 각주 문단
        return True
    if re.search(r'C\.O\.N\.T\.E\.N\.T\.S|contents|\b목\s*차\b', preview[:80], re.I):
        return True
    if re.match(r'^\d{1,3}[).]\s*(Cf\.|전게서|상게서|Ibid)', preview):
        return True
    biblio = len(re.findall(r'전게서|상게서|Cf\.|p\.\s*\d+|\(서울\s*[:：]|\d{4}년?\s*\.?\s*\d*[-–]\d+', preview))
    if biblio >= 2:
        return True
    # 출판 서지 정보만 있는 문단 (출판사 주소·전화·ISBN 등, 2026-12-23 캡처)
    if re.search(r'ISBN|ISSN', preview, re.I):
        return True
    pub = len(re.findall(
        r'출판사|발행인|발행처|발행일|인쇄인|인쇄소|편집인|정가|등록번호|'
        r'전화|팩스|FAX|TEL\b|주소\s*[:：]|우편번호|본사|지사|영업소|'
        r'\d{2,3}\)\s*\d{3,4}-\d{4}|\d{2,4}-\d{3,4}-\d{4}', preview, re.I))
    if pub >= 2:
        return True
    # 핵심어가 본문에 실제로 들어 있어야 한다 (칭의 -> 칭+의 분리 매칭 방지)
    if terms and not any(t in preview for t in terms):
        return True
    return False


def stem(w):
    if len(w) >= 3:
        for p in PARTICLES:
            if w.endswith(p) and len(w) - len(p) >= 1:
                return w[:-len(p)]
    return w


def _qstem(w):
    if w in KEEP:
        return w
    for e in ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= 1:
            w = w[:-len(e)]; break
    t = stem(w)
    if t in KEEP:
        return t
    for suf in ('이란', '란', '님'):  # 사랑이란->사랑, 예수님은->예수, 칭의란->칭의
        if t.endswith(suf) and len(t) - len(suf) >= 2:
            return t[:-len(suf)]
    if t == w and len(w) >= 2:  # '악과'처럼 두 글자+조사도 분리
        for p in PARTICLES:
            if w.endswith(p) and len(w) - len(p) >= 1:
                return w[:-len(p)]
    return t


# 질문 표현 접두어 (v13): '궁금해/궁금합니다', '알려줘/알려주세요',
# '설명해줘', '뭐야/뭐지/뭐예요'처럼 어미가 바뀌는 질문 말을 통째로 제외해,
# 같은 개념을 다르게 물어도 핵심어만 남아 같은 자료가 나오게 한다.
QUESTION_PREFIXES = ('궁금', '알려', '설명해', '설명하', '뭐', '뭔',
                     '여럿', '이유', '까닭',
                     '무엇', '어떻게', '어째서', '왜', '대해', '대한',
                     '가르쳐', '말해', '얘기해', '이야기해')


def _is_question_word(t):
    return t in STOP or any(t.startswith(p) for p in QUESTION_PREFIXES)


def title_terms(q):
    seen, out = set(), []
    for w in TOK.findall(q):
        t = _qstem_raw(w.lower())
        if t not in INTENT_WORDS and not _is_question_word(t) and t not in seen:
            seen.add(t); out.append(t)
    return out


def _qstem_raw(w):
    if w in KEEP:
        return w
    for e in ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= 1:
            w = w[:-len(e)]; break
    return stem(w)


# 실천·생활 질문 주제 매핑 (v16):
# "시험기간에 교회 나가야해요?"처럼 상황 표현으로 묻는 질문은 개념어가
# 없어서 엉뚱한 자료가 올라오고 설명이 거부됐다(2026-12-23 캡처).
# 상황 표현을 관련 개념어로 바꿔 검색한다. (상황 표현, 개념어 목록)
PRACTICE_TOPICS = (
    (('시험', '수능', '입시', '공부', '학원', '과외'),
     ('주일성수', '안식일', '예배', '우선순위')),
    (('주일', '일요일', '안식일'),
     ('주일성수', '안식일', '주일', '예배')),
    (('알바', '아르바이트', '근무', '출근', '야근'),
     ('주일성수', '안식일', '노동', '직장')),
    (('술', '음주', '맥주', '소주', '와인', '회식'),
     ('음주', '술', '취함')),
    (('담배', '흡연'),
     ('흡연', '담배')),
    (('게임', '스마트폰', '핸드폰', '유튜브', '인터넷', '중독'),
     ('중독', '절제', '게임')),
    (('연애', '이성교제', '데이트', '결혼', '혼전'),
     ('연애', '결혼', '순결', '이성교제')),
    (('직장', '회사', '상사', '취업', '이직'),
     ('직장', '소명', '노동')),
    (('학교', '친구', '왕따', '학폭'),
     ('학교', '친구', '전도')),
    (('돈', '헌금', '십일조', '재정', '부자', '재물', '빚', '대출'),
     ('헌금', '십일조', '재물', '청지기')),
    (('제사', '차례', '명절', '성묘'),
     ('제사', '우상숭배', '명절')),
    (('타투', '문신', '피어싱'),
     ('문신', '타투')),
    (('정치', '투표', '선거'),
     ('정치', '국가')),
    (('부모', '자녀', '가족', '효도'),
     ('부모', '자녀', '가족', '효도')),
    (('음식', '채식', '고기'),
     ('음식', '금식')),
    (('영화', '음악', '문화'),
     ('문화', '대중문화')),
)
# 흔해서 그것만 스친 문단은 근거로 보기 어려운 일반 개념어.
# 이런 개념어만 들어 있고 제목에도 없으면 관련성 부족으로 제외한다.
GENERIC_CONCEPTS = {'예배', '주일', '교회', '절제', '문화', '국가',
                    '가족', '친구', '음식', '노동', '하나님', '성경',
                    '예수', '죽음', '죄', '믿음', '은혜', '기도'}

PRACTICE_PATTERNS = (
    '어떻게 해야', '어떻게 살아', '실천', '적용', '해야 하나', '해야 해',
    '나가야', '가야 해', '가야 하나', '해도 돼', '해도 되', '해도 괜찮',
    '마셔도', '먹어도', '일해도', '쉬어도', '빠져도', '안 가도',
    '괜찮을까', '괜찮나요', '괜찮아', '죄인가', '죄예요', '죄인지',
    '허용', '금지', '옳은가', '바람직',
)


def practice_concepts(q):
    """실천 질문의 상황 표현을 관련 개념어 목록으로 바꾼다 (v16)."""
    text = q or ''
    concepts = []
    for triggers, mapped in PRACTICE_TOPICS:
        if any(t in text for t in triggers):
            for c in mapped:
                if c not in concepts:
                    concepts.append(c)
    # 교회·예배를 빠지는/가는 실천 질문은 주일성수 쪽으로 연결한다.
    if any(k in text for k in ('교회', '예배')) and \
            any(k in text for k in PRACTICE_PATTERNS):
        for c in ('주일성수', '안식일', '예배', '우선순위'):
            if c not in concepts:
                concepts.append(c)
    return concepts



# 개념 질문 표현 사전 (v17):
# "예수님이 왜 죽으셨어요?"처럼 일상 표현으로 묻는 심오한 질문도
# FAQ로 돌리지 않고 개념어로 바꿔 검색+AI 설명으로 답한다.
# (질문 표현, 개념어 목록)
CONCEPT_TOPICS = (
    (('교단', '교파', '교회가 왜 나뉘', '교회가 나뉜', '교회 분열',
      '종파', '장로교 감리교', '왜 갈라'),
     ('교단', '교파', '분열', '일치')),
    (('왜 죽으', '왜 십자가', '십자가에 죽', '십자가에서 죽', '예수님의 죽음',
      '예수님 죽음', '대신 죽'),
     ('십자가', '대속', '속죄')),
    (('하나님이 계신', '하나님 계신', '하나님이 있', '하나님은 있',
      '신은 있', '신이 있', '하나님 존재'),
     ('변증', '무신론', '유신론', '존재론')),
    (('하나님이 세', '성부 성자 성령', '삼위', '한 분인데 세'),
     ('삼위일체', '성부', '성자', '성령')),
    (('미리 정하', '예정', '선택받', '자유의지', '자유 의지'),
     ('예정', '선택', '자유의지')),
    (('왜 악', '악의 문제', '왜 고통', '왜 고난', '선하신데 왜',
      '하나님은 왜 침묵', '왜 침묵하'),
     ('악', '고난', '섭리')),
    (('죽으면', '죽은 뒤', '죽고 나면', '사후', '천국 가', '지옥 가',
      '죽음 이후'),
     ('죽음', '천국', '지옥', '부활')),
    (('구원받았는지', '구원 받았는지', '천국 갈 수 있', '구원의 확신'),
     ('구원', '확신', '칭의')),
    (('기도해도 응답', '기도 응답', '응답이 없', '응답 없'),
     ('기도', '응답')),
    (('성경 믿을', '성경이 사실', '성경 오류', '성경은 사실',
      '성경을 믿'),
     ('무오', '영감', '계시')),
    (('진화', '창조와 과학', '과학과 신앙'),
     ('창조', '진화')),
    (('성령이 뭐', '성령님은 누구', '성령은 누구', '성령이 누구'),
     ('성령', '삼위일체')),
    (('용서받', '죄 용서', '용서해 주'),
     ('회개', '용서', '사죄')),
    (('예수님 부활', '예수님의 부활', '죽은 사람 다시', '다시 살아나'),
     ('부활', '예수')),
    (('다시 오시', '다시 오실', '세상 끝', '재림', '종말'),
     ('재림', '종말')),
    (('행위로 구원', '믿음만', '믿음으로만', '선행으로'),
     ('칭의', '믿음', '행위', '은혜')),
    (('하나님이 사람', '사람이 되신', '인간이 되신'),
     ('성육신', '인성', '신성')),
    (('죄가 뭐', '죄란', '죄는 뭐', '원죄'),
     ('죄', '원죄', '타락')),
    (('은혜가 뭐', '은혜란', '은혜는 뭐'),
     ('은혜', '구원')),
)


def concept_concepts(q):
    """일상·심오한 질문 표현을 신학 개념어로 바꾼다 (v17)."""
    text = q or ''
    concepts = []
    for triggers, mapped in CONCEPT_TOPICS:
        if any(t in text for t in triggers):
            for c in mapped:
                if c not in concepts:
                    concepts.append(c)
    return concepts


def detect_intent(q):
    """질문 의도 구분 (v13, v16 실천 강화): 개념/본문/실천/비교."""
    text = q or ''
    if any(k in text for k in ('차이', '다른 점', '비교', ' vs ', 'VS')):
        return 'compare'
    if any(k in text for k in ('어디에 나와', '어디서 나와', '몇 장', '몇 절',
                                '성경 구절', '성경구절', '본문', '어느 책')):
        return 'bible'
    if concept_concepts(text):
        return 'concept'
    if any(k in text for k in PRACTICE_PATTERNS):
        return 'practice'
    # 생활 주제 표현이 있고 허용 여부를 묻는 형태면 실천으로 본다.
    if practice_concepts(text) and any(
            k in text for k in ('?', '요', '까', '나', '지')):
        return 'practice'
    if any(k in text for k in ('뭐야', '뭐지', '뭔가', '무엇', '궁금', '설명',
                                '뜻', '의미', '정의', '알려')):
        return 'concept'
    return 'general'


# 의도를 나타내는 말 자체는 검색 핵심어에서 뺀다 (개념어만 남김).
INTENT_WORDS = {'차이', '비교', '실천', '적용', '방법', '본문', '구절',
                '그럼', '그러면', '예를', '예시', '자세히', '필요해',
                '필요한', '필요', '더', '그게', '그것', '이게'}


def is_followup(q, terms):
    """직전 질문을 이어받는 후속 질문인지 (예: '그럼 왜 필요해?')."""
    text = q or ''
    if any(k in text for k in ('그럼', '그러면', '예를 들어', '예시',
                                '더 자세히', '그게 왜', '왜 필요')):
        return True
    return not terms


def query_terms(q):
    seen, out = set(), []
    for w in TOK.findall(q):
        t = _qstem(w.lower())
        if t in INTENT_WORDS or t.startswith(
                ('실천', '적용', '나와', '나오', '들어줘', '해줘')):
            continue
        if not _is_question_word(t) and t not in seen:
            seen.add(t); out.append(t)
    return out


def _relevance(item, concepts):
    """실천 매핑 개념어와의 관련성 점수 (v16). 관련 없으면 None.

    - 개념어가 제목·본문에 실제로 있어야 한다.
    - 일반 개념어(예배·주일 등)만 스치고 제목에도 없으면 제외한다.
      무관한 자료 8건을 채우던 문제(2026-12-23 캡처) 방지.
    - 여러 개념어가 함께 나오거나 제목에 있으면 우대한다.
    """
    title = item.get('title') or ''
    preview = item.get('preview') or ''
    present = [c for c in concepts if c in title or c in preview]
    if not present:
        return None
    specific = [c for c in present if c not in GENERIC_CONCEPTS]
    in_title = [c for c in present if c in title]
    if not specific and not in_title:
        return None
    return len(specific) * 2.0 + len(in_title) * 3.0 + len(present) * 0.5


class Searcher:
    def __init__(self, index_dir, nshard=4):
        self.index_dir = index_dir
        self.nshard = nshard
        self._local = threading.local()
        self._max_rowid = {}
        self._cache = OrderedDict()
        self._cache_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(nshard)  # 스레드·연결 재사용

    def _conn(self, si):
        conns = getattr(self._local, 'conns', None)
        if conns is None:
            conns = self._local.conns = {}
        if si not in conns:
            path = os.path.join(self.index_dir, f'shard-{si}.db')
            c = sqlite3.connect(f'file:{path}?mode=ro', uri=True,
                                check_same_thread=False)
            c.execute('PRAGMA mmap_size=4294967296')
            c.execute('PRAGMA cache_size=-65536')
            c.execute('PRAGMA temp_store=MEMORY')
            conns[si] = c
            if si not in self._max_rowid:
                self._max_rowid[si] = c.execute(
                    'SELECT max(rowid) FROM meta').fetchone()[0] or 0
        return conns[si]

    def _shard_top(self, args):
        """샤드 하나에서 (rowid, score) 상위 후보를 뽑는다."""
        si, terms, tterms, limit = args[:4]
        match_expr = args[4] if len(args) > 4 else None
        c = self._conn(si)
        match = match_expr or ' AND '.join(f'"{t}"' for t in terms)
        score = 'bm25(f, 5.0, 1.0)'
        cnt = c.execute('SELECT count(*) FROM f WHERE f MATCH ?',
                        (match,)).fetchone()[0]
        if cnt == 0:
            return si, 0, []
        if cnt <= EXACT_MAX:
            top = c.execute(
                f'SELECT rowid, {score} FROM f WHERE f MATCH ? '
                f'ORDER BY {score} LIMIT ?', (match, limit)).fetchall()
            return si, cnt, top
        # 후보가 많으면 층화 표본 재순위 + 제목 일치 부분집합
        per = max(20, SAMPLE_PER_SHARD // BUCKETS)
        maxr = self._max_rowid[si]
        got = {}
        for b in range(BUCKETS):
            lo = int(maxr * b / BUCKETS); hi = int(maxr * (b + 1) / BUCKETS)
            for rowid, s in c.execute(
                    f'SELECT rowid, {score} FROM f WHERE f MATCH ? '
                    'AND rowid>=? AND rowid<? LIMIT ?',
                    (match, lo, hi, per)):
                if rowid not in got or s < got[rowid]:
                    got[rowid] = s
        # 제목 일치 부분집합(핵심어 제목 / 원래 표현 제목)을 같은 척도로 합친다
        for tt in {tuple(terms), tuple(tterms)}:
            if not tt:
                continue
            if match_expr:  # OR 검색이면 제목도 OR로 맞춘다 (v16)
                title_match = 'title:(' + ' OR '.join(
                    f'"{t}"' for t in tt) + ')'
            else:
                title_match = ' AND '.join(f'title:"{t}"' for t in tt)
            tcnt = c.execute('SELECT count(*) FROM f WHERE f MATCH ?',
                             (title_match,)).fetchone()[0]
            if 0 < tcnt <= TITLE_MAX:
                for rowid, s in c.execute(
                        f'SELECT rowid, {score} FROM f WHERE f MATCH ? '
                        f'ORDER BY {score} LIMIT ?', (title_match, limit)):
                    if rowid not in got or s < got[rowid]:
                        got[rowid] = s
        top = sorted(got.items(), key=lambda kv: kv[1])[:limit]
        return si, cnt, top

    def _meta(self, si, rowid, score, terms=None, allow_heresy=False,
              allow_title_term=False):
        c = self._conn(si)
        m = c.execute('''SELECT d.title, m.preview, m.doc_id, m.chunk_index
                         FROM meta m
                         JOIN docs d ON d.doc_id = m.doc_id
                         WHERE m.rowid = ?''', (rowid,)).fetchone()
        if not m:
            return None
        if any(k in (m[0] or '') for k in ('영단어', '단어장', '필기용')):
            return None  # 단어장 등 비본문 자료 (v16)
        preview = clean_preview(m[1])
        if is_junk(preview, None if allow_title_term else terms):
            return None
        if allow_title_term and terms and not any(
                t in preview or t in (m[0] or '') for t in terms):
            return None
        if not allow_heresy and is_heresy_related(m[0], preview):
            return None
        # 인덱스에는 문단 앞부분(최대 300자)만 저장돼 있어 그대로는 잘려 보인다.
        # 같은 자료의 다음 문단 미리보기를 이어 붙여 '더 보기'로 펼칠 수 있게 한다.
        # 문단 중간(300자 이후)은 인덱스에 없으므로, 이어지는 부분은 화면에서
        # 생략 표시와 함께 구분해 보여준다 (없는 내용을 지어내지 않기 위함).
        truncated = len(m[1] or '') == 300 or len(m[1] or '') >= 800
        trimmed = sentence_trim(preview, truncated)
        if len(trimmed) >= 50 and (not terms or any(t in trimmed for t in terms)):
            preview = trimmed
        return {'score': score, 'title': m[0], 'preview': preview,
                'more': [], 'truncated': truncated,
                '_si': si, '_rowid': rowid, '_doc': m[2], '_chunk': m[3]}

    def _enrich(self, item):
        """최종 결과에만 다음 문단을 붙인다 (후보 전체에 붙이면 느려짐)."""
        si, rowid = item.pop('_si'), item.pop('_rowid')
        doc, chunk = item.pop('_doc'), item.pop('_chunk')
        c = self._conn(si)
        more = []
        total = len(item['preview'])
        # meta에는 doc_id 인덱스가 없어 조건 조회 시 전체를 훑는다(느림).
        # 청크는 문서 순서대로 rowid가 붙으므로 다음 rowid들을 직접 읽어
        # 같은 문서인지 확인하는 방식으로 빠르게 가져온다.
        # v7: 조회 구간을 넓혔다(+8 -> +40). 다음 문단들이 서지·각주 등으로
        # 걸러지면 구간 안에서 4개를 못 채워 '더 보기'가 사라지던 경우를 줄인다.
        rows = c.execute(
            '''SELECT doc_id, chunk_index, preview FROM meta
               WHERE rowid > ? AND rowid <= ? ORDER BY rowid''',
            (rowid, rowid + 40)).fetchall()
        for doc_id, chunk_index, p in rows:
            if doc_id != doc:
                break
            if chunk_index <= chunk:
                continue
            if len(more) >= 6:
                break
            t = clean_preview(p)
            if len(t) < 30 or JUNK_RE.search(t) or is_junk(t):
                continue
            t = sentence_trim(t, len(p or '') == 300 or len(p or '') >= 800)
            if len(t) < 30:
                continue
            more.append(t)
            total += len(t)
            if total >= 2000:
                break
        # v7: 처음부터 다음 문단까지 이어서 보여준다. 카드 본문이 300자
        # 미리보기에서 끊겨 "짤려 보인다"는 피드백(2026-12-23) 대응.
        # 문단 사이는 생략 표시(…)로 구분해, 없는 내용을 이어 붙인 것처럼
        # 보이지 않게 한다. 합친 뒤에도 남는 문단은 '더 보기'로 펼친다.
        merged = 0
        while more and len(item['preview']) < 620:
            item['preview'] += '\n…\n' + more.pop(0)
            merged += 1
        item['merged'] = merged
        item['more'] = more
        # 본문이 문장 부호로 끝나지 않으면 잘린 것으로 표시해 화면에 …를 붙인다.
        if not re.search(r'[.!?…。」”)\]]\s*$', item['preview']):
            item['truncated'] = True
        return item

    def _run(self, terms, limit, tterms=None, allow_heresy=False,
             match_expr=None, concepts=None):
        parts = list(self._pool.map(
            self._shard_top,
            [(si, terms, tterms or terms, limit * 120, match_expr)
             for si in range(self.nshard)]))
        cand = sorted(((s, si, r) for si, cnt, top in parts for r, s in top),
                      key=lambda x: x[0])
        total = sum(cnt for _, cnt, _ in parts)
        results, seen = [], set()
        # 실천 매핑 검색(v16)은 후보를 더 훑어 관련성 필터를 통과한 것만 남긴다.
        scan = 3000 if concepts else 1500
        for s, si, r in cand[:scan]:
            item = self._meta(si, r, s, terms, allow_heresy,
                              allow_title_term=bool(concepts))
            if not item:
                continue
            if concepts:
                item['_rel'] = _relevance(item, concepts)
                if item['_rel'] is None:
                    continue
            fingerprint = re.sub(r'\W+', '', item['preview'])[:80]
            title_key = re.sub(r'\W+', '', item['title'])[:28]
            if title_key in seen or fingerprint in seen:
                continue
            seen.add(title_key); seen.add(fingerprint)
            results.append(item)
            if len(results) >= (limit * 3 if concepts else limit):
                break
        if concepts:
            # 관련성 높은 순으로 다시 정렬하고, 무관한 자료로 채우지 않는다.
            results.sort(key=lambda x: x['score'] - x.pop('_rel'))
            results = results[:limit]
        for item in results:
            self._enrich(item)
        return results, total

    def search(self, q, limit=5, prev_terms=None):
        # v16: 실천·생활 질문은 상황 표현을 개념어로 바꿔 OR 검색한다.
        if detect_intent(q) == 'practice':
            concepts = practice_concepts(q)
            if concepts:
                key = ('practice:' + ' '.join(concepts), limit)
                with self._cache_lock:
                    hit = self._cache.get(key)
                    if hit is not None:
                        self._cache.move_to_end(key)
                        return hit[0], concepts, hit[1]
                match_expr = ' OR '.join(f'"{c}"' for c in concepts)
                results, total = self._run(
                    concepts, limit, concepts,
                    query_is_heresy_topic(q),
                    match_expr=match_expr, concepts=concepts)
                with self._cache_lock:
                    self._cache[key] = (results, total)
                    while len(self._cache) > 200:
                        self._cache.popitem(last=False)
                return results, concepts, total
        # v17: 일상·심오한 표현은 개념어로 바꿔 OR 검색한다.
        concepts = concept_concepts(q)
        if concepts:
            key = ('concept:' + ' '.join(concepts), limit)
            with self._cache_lock:
                hit = self._cache.get(key)
                if hit is not None:
                    self._cache.move_to_end(key)
                    return hit[0], concepts, hit[1]
            match_expr = ' OR '.join(f'"{c}"' for c in concepts)
            results, total = self._run(
                concepts, limit, concepts, query_is_heresy_topic(q),
                match_expr=match_expr, concepts=concepts)
            if results:
                with self._cache_lock:
                    self._cache[key] = (results, total)
                    while len(self._cache) > 200:
                        self._cache.popitem(last=False)
                return results, concepts, total
        terms = query_terms(q)
        # v13 후속 질문 맥락: '그럼 왜 필요해?'처럼 개념어가 없으면
        # 직전 질문의 핵심 개념을 이어받아 검색한다.
        if prev_terms and is_followup(q, terms):
            merged = list(prev_terms)
            for t in terms:
                if t not in merged:
                    merged.append(t)
            terms = merged
        if not terms:
            return [], terms, 0
        key = (' '.join(terms), limit)
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return hit[0], terms, hit[1]
        allow_heresy = query_is_heresy_topic(q)
        results, total = self._run(terms, limit, title_terms(q), allow_heresy)
        if len(results) < limit and len(terms) >= 2:
            # v13: 결과가 적으면(1건 등) 핵심어를 줄여 넓혀 채운다.
            # 개념 설명 질문에서 근거가 1건만 나오던 문제 대응.
            # 긴 핵심어(개념어일 가능성이 큼)부터 남긴다.
            longest = sorted(terms, key=len, reverse=True)
            seen_titles = {re.sub(r'\W+', '', r['title'])[:28]
                           for r in results}
            for n in (2, 1):
                if n >= len(terms):
                    continue
                more, more_total = self._run(
                    longest[:n], limit, longest[:n], allow_heresy)
                for item in more:
                    title_key = re.sub(r'\W+', '', item['title'])[:28]
                    if title_key in seen_titles:
                        continue
                    seen_titles.add(title_key)
                    results.append(item)
                    if len(results) >= limit:
                        break
                total = max(total, more_total)
                if len(results) >= limit:
                    break
        with self._cache_lock:
            self._cache[key] = (results, total)
            while len(self._cache) > 200:
                self._cache.popitem(last=False)
        return results, terms, total

    def warm(self):
        """시작 시 흔한 핵심어를 미리 검색해 캐시와 디스크 캐시를 데운다."""
        for t in WARM_TERMS:
            try:
                self.search(t)
            except Exception:
                pass

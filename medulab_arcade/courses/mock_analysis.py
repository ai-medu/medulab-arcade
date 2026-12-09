"""모의고사 한 회차를 문항별로 분석한다 : 어디서 많이 틀렸는지, 누구를 어떻게 도우면 합격선(80점)에 닿는지.

학생 점수는 MockExamResult 에 저장된 '문항별 결과(detail)'를 쓰고, 문항의 영역·정답은 항목 본문에서 읽는다.
"""
import html
import re
from collections import Counter

from .mock_exam import ATTR, CARD, POINTS, TAGS, TITLE, parse_questions
from .models import MockExamResult

PASS_SCORE = 80
NEAR_SCORE = 60            # 이 점수 이상이면 '조금만 더 하면 합격'으로 본다

SKILLS = ['문제 정의', '기초 정보 분석', '시각화 분석', '데이터 가공', '모델 학습', '모델 활용·해석']

# 영역마다 강사가 짚어 줄 요점 (교재와 AIDU ez 화면 기준)
SKILL_TIPS = {
    '문제 정의': "‘○○을 예측하는 모델’에서 ○○이 종속변수예요. 답이 숫자면 회귀, 정해진 종류면 분류 — 두 가지를 한 번에 묻는 문제가 많아요.",
    '기초 정보 분석': "[데이터 분석 → 기초 정보 분석]에서 데이터 범위를 ‘전체’로 두고 [분석하기]를 눌렀는지 확인시켜 주세요. "
                 "sd=표준편차, missing(칼럼) / missing cells(전체) 구분, distinct는 빈칸 제외, 반올림 자릿수를 자주 놓쳐요.",
    '시각화 분석': "X·Y·Hue 설정과 범례 더블클릭(한 그룹만 보기)을 직접 해 보게 해 주세요. 상관관계는 ‘가장 큰’이면 부호를 뗀 절댓값, "
               "‘양의/음의’면 부호까지 봐요. 박스차트는 q1·median·q3·upper fence를 마우스로 읽어요.",
    '데이터 가공': "결측치는 숫자 → mean/median, 글자 → most_frequent로 채우고 [적용] 뒤 반드시 [가공 데이터 저장]을 눌러야 다음 문항에 이어져요. "
               "Standard = (값−평균)÷표준편차, Min-Max = (값−최소)÷(최대−최소), 원-핫 칼럼 수 = 전체 − 범주형 + 고유값 합.",
    '모델 학습': "Output·Input·제외 칼럼, 범주형 인코더 sparse, 분류=classifier·softmax / 회귀=regressor·linear, FC 레이어·Epochs 같은 "
             "설정값을 문제에 적힌 그대로 한 칸씩 확인하게 해 주세요. 끝나면 [모델 저장]!",
    '모델 활용·해석': "변수 영향도는 ‘두 번째로’, ‘가장 적은’ 같은 순서 조건을 읽게 하고, 시뮬레이션에는 가공된 값(_IM, _SS)을 넣게 해 주세요. "
                 "딥러닝 값은 매번 달라서 허용 범위로 채점해요.",
}

LABEL = re.compile(r'\[문제\s*(\d+)\]\s*(?:([^<·\n]{1,18}?)\s*·)?')

ACTIVITY_WORDS = ('[ai 모델 활용]', '영향', '시뮬레이션', '중요한 요소')
TRAINING_WORDS = ('[ai 모델 학습]', '딥러닝', 'fc레이어', 'mse', 'mae', '정확도', 'accuracy', '고도화', '모델 학습',
                  '출력 활성함수')
PREP_WORDS = ('[데이터 가공]', 'scaler', '스케일', '원-핫', '인코딩', '가공 데이터')
CHART_WORDS = ('시각화', '분포', '박스', '히트맵', '상관', '차트', 'hue')


def classify(label, text):
    """문항 제목의 구분 말(예: '시각화 ①')과 본문 낱말로 영역을 정한다."""
    label, low = (label or '').strip(), (text or '').lower()
    squeezed = label.replace(' ', '')
    if label.startswith('문제 정의'):
        return SKILLS[0]
    if '시각화' in label:
        return SKILLS[2]
    if '기초정보' in squeezed:
        return SKILLS[1]
    if label.startswith('데이터 가공'):
        return SKILLS[3]
    if any(k in low for k in ACTIVITY_WORDS) or ('모델로' in low and '예측' in low):
        return SKILLS[5]
    if any(k in low for k in TRAINING_WORDS):
        return SKILLS[4]
    if ('결측' in low and ('처리' in low or '대체' in low)) or any(k in low for k in PREP_WORDS):
        return SKILLS[3]
    if '종속변수' in low:
        return SKILLS[0]
    if any(k in low for k in CHART_WORDS):
        return SKILLS[2]
    return SKILLS[1]


def _answer_text(q, options):
    a, t = q['attrs'], q['qtype']
    if t == 'mcq':
        return options.get(a.get('correct'), f"{int(a.get('correct', 0)) + 1}번")
    if t == 'range':
        return f"{a.get('min')} ~ {a.get('max')} 사이"
    if t == 'pick':
        return f"{a.get('count')}개 (후보: {a.get('allowed', '').replace('|', ', ')})"
    if t == 'lt':
        return f"0 이상 {a.get('answer')} 미만"
    if t == 'gt':
        return f"{a.get('answer')} 초과 1 이하"
    if t == 'text':
        return ' 또는 '.join(' + '.join(g.split('+')) for g in a.get('answer', '').split('|'))
    tol = a.get('tol')
    return f"{a.get('answer')}" + (f" (±{tol})" if tol and float(tol) else '')


def catalog(explain_html):
    """문항 목록 : 번호, 영역, 문제 요약, 배점, 정답 표시, 객관식 보기"""
    text = explain_html or ''
    found = list(CARD.finditer(text))
    questions = parse_questions(text)
    out = []
    for i, (m, q) in enumerate(zip(found, questions), start=1):
        end = found[i].start() if i < len(found) else len(text)
        title = TITLE.search(text, m.end(), end)
        plain = html.unescape(TAGS.sub(' ', re.sub(r'<br\s*/?>|</li>', ' ', title.group(1)))) if title else ''
        plain = re.sub(r'\s+', ' ', plain).strip()
        head = LABEL.search(plain)
        number = int(head.group(1)) if head else i
        label = (head.group(2) or '').strip() if head else ''
        rest = plain[head.end():] if head else plain
        body = re.sub(r'^\s*\d+\s*점\s*', '', POINTS.sub('', rest)).strip(' ·')
        options = {}
        for om in re.finditer(r'<button[^>]*class="jz-opt"[^>]*data-idx="(\d+)"[^>]*>(.*?)</button>', text[m.end():end], re.S):
            options[om.group(1)] = html.unescape(TAGS.sub('', om.group(2))).strip()
        out.append({'qid': q['qid'], 'number': number, 'skill': classify(label, body), 'label': label,
                    'text': body, 'points': q['points'], 'qtype': q['qtype'], 'options': options,
                    'answer': _answer_text(q, options)})
    return out


def _round(x):
    return round(x + 1e-9)


def analyze(lecture, item):
    """한 특강 코드의 학생들이 낸 한 회차 모의고사를 분석한다."""
    qs = catalog(item.explain_html)
    guests = sorted(lecture.guests.select_related('user'), key=lambda g: (g.student_no or '9999', g.student_name))
    latest = {}
    for r in MockExamResult.objects.filter(item=item, user__lecture_guest__lecture=lecture).order_by('created_at', 'id'):
        latest[r.user_id] = r
    students, missing = [], []
    for g in guests:
        r = latest.get(g.user_id)
        if r is None:
            missing.append(g)
            continue
        detail = {d['qid']: d for d in (r.detail or [])}
        students.append({'guest': g, 'result': r, 'score': r.score, 'detail': detail})
    submitted = len(students)

    near = [s for s in students if NEAR_SCORE <= s['score'] < PASS_SCORE]
    rows = []
    for q in qs:
        wrong = [s for s in students if q['qid'] in s['detail'] and not s['detail'][q['qid']]['ok']]
        asked = sum(1 for s in students if q['qid'] in s['detail'])
        counter = Counter()
        for s in wrong:
            given = (s['detail'][q['qid']].get('given') or '').strip()
            if q['qtype'] == 'mcq' and given.isdigit():
                given = q['options'].get(given, f'{int(given) + 1}번')
            counter[given or '(답을 쓰지 않음)'] += 1
        gain = sum(1 for s in near if q['qid'] in s['detail'] and not s['detail'][q['qid']]['ok']
                   and s['score'] + q['points'] >= PASS_SCORE - 0.5)
        rows.append(dict(q, asked=asked, wrong=len(wrong), correct=asked - len(wrong),
                         rate=_round((asked - len(wrong)) / asked * 100) if asked else None,
                         top_wrong=counter.most_common(3),
                         wrong_names=[s['guest'].name for s in wrong], near_gain=gain))
    by_number = {r['qid']: r for r in rows}

    skills = []
    for name in SKILLS:
        mine = [r for r in rows if r['skill'] == name]
        if not mine:
            continue
        asked = sum(r['asked'] for r in mine)
        correct = sum(r['correct'] for r in mine)
        lost = sum((r['wrong']) * r['points'] for r in mine)
        skills.append({'name': name, 'count': len(mine), 'numbers': [r['number'] for r in mine],
                       'rate': _round(correct / asked * 100) if asked else None,
                       'lost': round(lost / submitted, 1) if submitted else 0, 'tip': SKILL_TIPS[name],
                       'tips': [t.strip() for t in SKILL_TIPS[name].replace('. ', '.\n').split('\n') if t.strip()]})

    for s in students:
        s['missed'] = [by_number[q['qid']]['number'] for q in qs
                       if q['qid'] in s['detail'] and not s['detail'][q['qid']]['ok']]
        s['status'] = ('pass' if s['score'] >= PASS_SCORE else 'near' if s['score'] >= NEAR_SCORE else 'low')
        s['gap'] = max(0, PASS_SCORE - s['score'])
    students.sort(key=lambda s: (-s['score'], s['guest'].student_no or ''))

    scores = [s['score'] for s in students]
    summary = {
        'entered': len(guests), 'submitted': submitted, 'missing': missing,
        'average': round(sum(scores) / submitted, 1) if submitted else None,
        'passed': sum(1 for s in scores if s >= PASS_SCORE), 'near': len(near),
        'low': sum(1 for s in scores if s < NEAR_SCORE),
        'pass_rate': _round(sum(1 for s in scores if s >= PASS_SCORE) / submitted * 100) if submitted else None,
    }
    return {'questions': rows, 'skills': skills, 'students': students, 'summary': summary,
            'help': _help(rows, skills, summary, near)}


def _help(rows, skills, summary, near):
    """강사가 무엇을 더 도우면 합격이 늘어나는지 알려 주는 제안.

    각 항목: title, icon, tone, facts(핵심 숫자 [(값, 설명)]), rows(문항 표), todo(해 줄 일 목록),
    chips(이름/문항 칩). 화면에서는 긴 문장 대신 이 조각들을 나눠 보여 준다.
    """
    tips = []
    if not summary['submitted']:
        return [{'title': '아직 제출한 학생이 없어요', 'icon': '⏳', 'tone': 'info',
                 'todo': ['학생들이 채점하기를 누르면 분석이 나와요.']}]
    graded = [r for r in rows if r['asked']]
    # 1) 합격선 근처 학생을 합격시킬 문항
    if near:
        chosen = sorted((r for r in graded if r['near_gain']), key=lambda r: (-r['near_gain'], -r['wrong']))[:3]
        if chosen:
            tips.append({'title': f"합격선(80점) 바로 아래 학생 {len(near)}명", 'icon': '🎯', 'tone': 'warn',
                         'facts': [(f"{len(near)}명", '60~79점')],
                         'note': '이 학생들이 아래 문항을 맞히면 바로 합격선에 닿아요.',
                         'rows': [{'number': r['number'], 'skill': r['skill'],
                                   'value': f"{r['near_gain']}명 합격 가능"} for r in chosen],
                         'todo': ['위 문항의 풀이를 먼저 같이 짚어 주세요.']})
    # 2) 가장 약한 영역
    weak = [s for s in skills if s['rate'] is not None]
    if weak:
        worst = min(weak, key=lambda s: (s['rate'], -s['lost']))
        if worst['rate'] < 85:
            tips.append({'title': f"가장 약한 영역 : {worst['name']}", 'icon': '📉', 'tone': 'bad',
                         'facts': [(f"{worst['rate']}%", '정답률'), (f"-{worst['lost']}점", '학생 1명당 잃은 점수')],
                         'chips': [f"{n}번" for n in worst['numbers']],
                         'todo': [t.strip() for t in worst['tip'].replace('. ', '.\n').split('\n') if t.strip()]})
    # 3) 가장 많이 틀린 문항
    hardest = sorted((r for r in graded if r['wrong']), key=lambda r: (-r['wrong'], r['number']))[:3]
    if hardest:
        tips.append({'title': '가장 많은 학생이 틀린 문항', 'icon': '❗', 'tone': 'bad',
                     'rows': [{'number': r['number'], 'skill': r['skill'], 'value': f"{r['wrong']}명 오답",
                               'answer': r['answer'],
                               'wrong_top': (f"{r['top_wrong'][0][0]} ({r['top_wrong'][0][1]}명)" if r['top_wrong'] else '')}
                              for r in hardest]})
    # 4) 점수가 많이 낮은 학생
    if summary['low']:
        tips.append({'title': f"60점 미만 학생 {summary['low']}명", 'icon': '🛟', 'tone': 'bad',
                     'facts': [(f"{summary['low']}명", '보충 필요')],
                     'todo': ['AIDU 기본 조작(메뉴 찾기, 데이터 범위 전체, 저장 버튼)부터 옆에서 같이 해 주세요.',
                              '앞쪽 분석·가공 문항을 모두 맞히면 64점이 되어 합격선이 가까워져요.']})
    # 5) 미제출
    if summary['missing']:
        names = [g.name for g in summary['missing'][:12]]
        if len(summary['missing']) > 12:
            names.append(f"외 {len(summary['missing']) - 12}명")
        tips.append({'title': f"아직 제출하지 않은 학생 {len(summary['missing'])}명", 'icon': '📭', 'tone': 'info',
                     'chips': names})
    if summary['pass_rate'] is not None and summary['pass_rate'] >= 80 and not near:
        tips.insert(0, {'title': '이 회차는 대부분 합격선을 넘었어요', 'icon': '🎉', 'tone': 'good',
                        'todo': ['남은 오답을 짚어 주거나 다음 회차로 넘어가도 좋아요.']})
    return tips

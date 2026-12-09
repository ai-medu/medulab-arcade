"""모의고사 : 서버에서 채점해 점수를 저장하고, 모의고사 카드 순서(회차)를 바꾼다.

점수는 브라우저가 보낸 점수를 믿지 않고, 학생이 보낸 답을 항목의 문항 정의(data-* 속성)와
서버에서 다시 비교해 계산한다. 채점 규칙은 모의고사 본문의 jzGradeAll 과 같다.
"""
import html
import json
import re

from django.contrib.auth.decorators import login_required, user_passes_test
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST

from .models import Chapter, Item, LectureGuest, MockExamResult

CARD = re.compile(r'<div class="jz-card"([^>]*\bdata-qid="[^"]+"[^>]*)>')
ATTR = re.compile(r'data-([\w-]+)="([^"]*)"')
TITLE = re.compile(r'<div class="jz-quiz-title">(.*?)</div>', re.S)
POINTS = re.compile(r'\xb7\s*(\d+)\s*점')
TAGS = re.compile(r'<[^>]+>')
TITLE_NO = re.compile(r'^(\s*)모의고사\s*\d+\s*회')


def parse_questions(explain_html):
    """항목 본문에서 문항 목록을 뽑는다. [{qid, qtype, attrs, points}]"""
    text = explain_html or ''
    found = list(CARD.finditer(text))
    questions = []
    for i, m in enumerate(found):
        attrs = {k: html.unescape(v) for k, v in ATTR.findall(m.group(1))}
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        title = TITLE.search(text, m.end(), end)
        points = POINTS.search(html.unescape(TAGS.sub('', title.group(1)))) if title else None
        questions.append({
            'qid': attrs.get('qid'), 'qtype': attrs.get('qtype', 'num'), 'attrs': attrs,
            'points': int(points.group(1)) if points else None,
        })
    total = len(questions)
    for q in questions:
        if q['points'] is None:
            q['points'] = 100 / total if total else 0
    return questions


def _number(value):
    """브라우저의 parseFloat(값.replace(',', '').replace(/[^0-9.\\-]/g, '')) 와 같은 결과"""
    cleaned = re.sub(r'[^0-9.\-]', '', (value or '').replace(',', ''))
    m = re.match(r'-?(\d+\.?\d*|\.\d+)', cleaned)
    return float(m.group()) if m else None


def is_correct(question, given):
    attrs, qtype, given = question['attrs'], question['qtype'], (given or '')
    if qtype == 'mcq':
        return str(given).strip() != '' and str(given).strip() == attrs.get('correct')
    if qtype == 'text':
        norm = re.sub(r'[,\s%]', '', given.lower())
        return any(all(t.lower() in norm for t in group.split('+')) for group in attrs.get('answer', '').split('|'))
    if qtype == 'pick':   # 변수 이름 여러 개 고르기 : 개수가 맞고, 중복 없이, 허용된 이름만
        words = [w for w in re.split(r'[^a-z_]+', given.lower().replace('_im', '')) if w]
        allowed = attrs.get('allowed', '').split('|')
        return (len(words) == int(attrs.get('count') or 0) and len(set(words)) == len(words)
                and all(w in allowed for w in words))
    value = _number(given)
    if value is None:
        return False
    try:
        if qtype == 'range':   # 딥러닝 결과처럼 매번 달라지는 값 : 허용 범위 안이면 정답
            return float(attrs['min']) <= value <= float(attrs['max'])
        if qtype == 'lt':
            return 0 <= value < float(attrs['answer'])
        if qtype == 'gt':
            return float(attrs['answer']) < value <= 1
        return abs(value - float(attrs['answer'])) <= float(attrs.get('tol') or 0)
    except (KeyError, ValueError):
        return False   # 알 수 없는 문항 형식은 오답으로 처리 (서버 오류로 번지지 않게)


def grade(explain_html, answers):
    """(점수 0~100, 맞힌 문항 수, 전체 문항 수, 문항별 결과)"""
    questions = parse_questions(explain_html)
    earned = total_points = correct = 0
    detail = []
    for q in questions:
        given = answers.get(q['qid'], '')
        ok = is_correct(q, given)
        total_points += q['points']
        if ok:
            earned += q['points']
            correct += 1
        detail.append({'qid': q['qid'], 'ok': ok, 'given': str(given)[:200], 'points': q['points']})
    score = int(earned / total_points * 100 + 0.5) if total_points else 0
    return score, correct, len(questions), detail


@login_required
@require_POST
def mock_submit(request):
    """모의고사 답안을 받아 서버에서 채점하고 점수를 저장한다."""
    item = get_object_or_404(Item, id=request.POST.get('item_id') or 0)
    questions = parse_questions(item.explain_html)
    if not questions:
        return JsonResponse({'ok': False, 'error': '채점할 문항이 없는 항목이에요.'}, status=400)
    try:
        answers = json.loads(request.POST.get('answers') or '{}')
        if not isinstance(answers, dict):
            raise ValueError
    except ValueError:
        return JsonResponse({'ok': False, 'error': '답안 형식이 올바르지 않아요.'}, status=400)
    answers = {str(k): v if isinstance(v, str) else str(v) for k, v in answers.items()}
    score, correct, total, detail = grade(item.explain_html, answers)
    # 특강 입장 코드 학생은 [종료]를 눌렀을 때(final=1)만 점수를 남기고, 정회원은 제출할 때마다 남긴다.
    is_guest = LectureGuest.objects.filter(user=request.user).exists()
    is_final = request.POST.get('final') == '1'
    recorded = is_guest == is_final
    if recorded and is_guest:   # 창을 닫을 때·종료할 때 같은 답안이 두 번 와도 한 번만 남긴다
        last = MockExamResult.objects.filter(user=request.user, item=item).first()
        if last and [d.get('given') for d in last.detail] == [d['given'] for d in detail]:
            recorded = False
    if recorded:
        MockExamResult.objects.create(user=request.user, item=item, score=score, correct=correct,
                                      total=total, detail=detail)
    return JsonResponse({'ok': True, 'score': score, 'correct': correct, 'total': total, 'recorded': recorded})


# ---------------------------------------------------------------- 카드 순서 바꾸기
def renumber_titles(chapter, ordered):
    """순서대로 번호를 다시 매기고, 제목 앞의 '모의고사 N회'를 새 순서에 맞게 고친다."""
    for number, item in enumerate(ordered, start=1):
        item.number = number
        fields = ['number']
        if '모의고사' in chapter.title:
            title = TITLE_NO.sub(lambda m: f'{m.group(1)}모의고사 {number}회', item.title, count=1)
            if title != item.title:
                item.title, fields = title, fields + ['title']
        item.save(update_fields=fields)


@login_required
@user_passes_test(lambda u: u.is_staff or u.is_superuser)
@require_POST
def chapter_reorder(request, chapter_id):
    chapter = get_object_or_404(Chapter, id=chapter_id)
    ids = [i for i in request.POST.getlist('ids') if i.isdigit()]
    with transaction.atomic():
        items = {str(i.id): i for i in Item.objects.select_for_update().filter(chapter=chapter)}
        if len(ids) != len(set(ids)) or set(ids) != set(items):
            return JsonResponse({'ok': False, 'error': '목록이 바뀌었어요. 새로고침한 뒤 다시 해 주세요.'}, status=409)
        renumber_titles(chapter, [items[i] for i in ids])
    from .views import exam_card_title
    return JsonResponse({'ok': True, 'items': [
        {'id': items[i].id, 'number': items[i].number, 'title': exam_card_title(items[i].title)} for i in ids]})

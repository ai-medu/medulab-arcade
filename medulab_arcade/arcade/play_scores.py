"""플레이존 게임 공유 순위표 API.

게임은 작품 페이지 안의 iframe(같은 사이트)에서 실행되므로 fetch 로 직접 호출한다.
GET  /play/<slug>/scores/  -> 상위 10명과 내 기록
POST /play/<slug>/scores/  -> {"score": 123.4} 로 내 최고 기록 제출 (로그인 필요, 더 높을 때만 갱신, 상위 10명만 저장)
순위표에는 닉네임 > 이름 순으로만 보여 주고, 아이디(생년월일이 들어 있음)는 절대 노출하지 않는다.
"""
import json
import math

from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from .models import Project, ProjectScore

TOP_COUNT = 10
MAX_SCORE = 1_000_000


def _public_name(user):
    profile = getattr(user, 'profile', None)
    name = ''
    if profile is not None:
        name = (profile.nickname or profile.real_name or '').strip()
    return name or '익명'


def _snapshot(project, user):
    top = [
        {'name': _public_name(row.user), 'score': row.score}
        for row in ProjectScore.objects.filter(project=project).select_related('user', 'user__profile')[:TOP_COUNT]
    ]
    me = None
    if user.is_authenticated:
        mine = ProjectScore.objects.filter(project=project, user=user).first()
        if mine:
            rank = ProjectScore.objects.filter(project=project, score__gt=mine.score).count() + 1
            me = {'score': mine.score, 'rank': rank}
    return {
        'logged_in': user.is_authenticated,
        'my_name': _public_name(user) if user.is_authenticated else '',
        'top': top,
        'me': me,
    }


@never_cache
@ensure_csrf_cookie
@require_http_methods(['GET', 'POST'])
def project_scores(request, slug):
    project = get_object_or_404(Project, slug=slug, status='approved')

    if request.method == 'POST':
        if not request.user.is_authenticated:
            return JsonResponse({'error': 'login_required'}, status=401)
        try:
            score = float(json.loads(request.body or b'{}').get('score'))
        except (ValueError, TypeError, AttributeError):
            return JsonResponse({'error': 'bad_score'}, status=400)
        if not math.isfinite(score) or score < 0 or score > MAX_SCORE:
            return JsonResponse({'error': 'bad_score'}, status=400)
        score = round(score, 1)
        with transaction.atomic():
            row, created = ProjectScore.objects.select_for_update().get_or_create(
                project=project, user=request.user, defaults={'score': score})
            if not created and score > row.score:
                row.score = score
                row.save(update_fields=['score', 'updated_at'])
            # 순위표에는 상위 10명만 남긴다 (밀려난 기록과 10위 밖 기록은 지운다)
            keep = list(ProjectScore.objects.filter(project=project).values_list('pk', flat=True)[:TOP_COUNT])
            ProjectScore.objects.filter(project=project).exclude(pk__in=keep).delete()

    return JsonResponse(_snapshot(project, request.user))

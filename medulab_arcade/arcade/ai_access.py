"""AI활용 클래스 도구 카드별 공개 설정.

공개(public): 누구나 열 수 있음 / 카드만 공개(card_only): 목록에 카드는 보이지만 열 수 없음(🔒) /
비공개(private): 목록에서 숨기고 열 수도 없음. 관리자(is_staff)는 항상 열 수 있다.
설정이 없는 카드는 '공개'. 보호 대상은 카드의 메인 페이지(url_name)이다.
"""
from django.shortcuts import render

from .models import AIToolAccess

PUBLIC, CARD_ONLY, PRIVATE = AIToolAccess.PUBLIC, AIToolAccess.CARD_ONLY, AIToolAccess.PRIVATE


def access_map():
    return dict(AIToolAccess.objects.values_list('key', 'mode'))


def _url_to_key():
    from .views import AI_PROMPT_CARDS
    return {c['url_name']: c['key'] for c in AI_PROMPT_CARDS}


class AIToolAccessMiddleware:
    """카드 메인 페이지를 공개 설정에 맞게 막는다 (관리자는 통과)."""

    def __init__(self, get_response):
        self.get_response = get_response
        self._map = None

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = getattr(request, 'resolver_match', None)
        name = match.url_name if match else None
        if not name:
            return None
        if self._map is None:
            self._map = _url_to_key()
        key = self._map.get(name)
        if not key:
            return None
        user = getattr(request, 'user', None)
        if user is not None and user.is_staff:
            return None
        mode = access_map().get(key, PUBLIC)
        if mode == PUBLIC:
            return None
        return render(request, 'arcade/ai_tool_locked.html', {'mode': mode}, status=403)

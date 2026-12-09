"""AI활용 클래스 도구 카드별 공개 설정.

전체공개(public): 누구나 / 회원공개(member): 로그인한 승인 회원 / 강사공개(teacher): 강사회원·메듀랩 강사 /
메듀랩 공개(medulab): 메듀랩 학생·학부모·강사 / 스텝공개(staff): 메듀랩 스텝 / 비공개(private): 관리자만(목록에서도 숨김).
관리자(is_staff)는 항상 열 수 있다. 설정이 없는 카드는 '전체공개'. 보호 대상은 카드의 메인 페이지(url_name)이다.
조건에 맞지 않는 사람에게는 카드는 보이되 🔒로 잠기고(비공개는 숨김), 주소로 들어오면 안내 페이지가 나온다.
"""
from django.shortcuts import render

from .models import AIToolAccess

PUBLIC, MEMBER, TEACHER, MEDULAB, STAFF, PRIVATE = (
    AIToolAccess.PUBLIC, AIToolAccess.MEMBER, AIToolAccess.TEACHER, AIToolAccess.MEDULAB, AIToolAccess.STAFF, AIToolAccess.PRIVATE)

TEACHER_TYPES = ('teacher', 'medulab_teacher')
MEDULAB_TYPES = ('medulab_member', 'medulab_parent', 'medulab_teacher')


def access_map():
    return dict(AIToolAccess.objects.values_list('key', 'mode'))


def can_access(user, mode):
    """이 회원이 해당 공개 설정의 도구를 열 수 있는가"""
    if mode == PUBLIC:
        return True
    if user is None or not user.is_authenticated:
        return False
    if user.is_staff:
        return True
    if mode == PRIVATE:
        return False
    profile = getattr(user, 'profile', None)
    if profile is None or not profile.is_approved:
        return False
    if mode == MEMBER:
        return True
    if mode == TEACHER:
        return profile.user_type in TEACHER_TYPES
    if mode == STAFF:
        return profile.user_type == 'medulab_staff'
    if mode == MEDULAB:
        return profile.user_type in MEDULAB_TYPES
    return False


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
        mode = access_map().get(key, PUBLIC)
        user = getattr(request, 'user', None)
        if can_access(user, mode):
            return None
        return render(request, 'arcade/ai_tool_locked.html', {
            'mode': mode, 'mode_label': dict(AIToolAccess.MODE_CHOICES).get(mode, ''),
            'logged_in': bool(user and user.is_authenticated)}, status=403)

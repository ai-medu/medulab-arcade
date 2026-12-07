"""항목(Item)의 공개 대상. 관리자는 항상 볼 수 있고, 다른 사람은 설정에 따라 본다.

- 비공개(is_hidden): 아무에게도 안 보인다.
- 전체 공개(audience 빈 값): 지금까지와 같은 규칙으로 보인다.
- 일부 공개(audience): 고른 회원 유형(승인 완료)에게만 보인다. 문제를 열 수 있는 권한 규칙은 그대로다.
"""
from django.db.models import Q
from django.http import Http404

from .models import Item

AUDIENCES = Item.AUDIENCES


def can_see_hidden(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser)


def open_to(user, prefix=''):
    """관리자 예외 없이, 이 회원에게 공개된 항목을 고르는 조건. 진도율 계산에도 쓴다."""
    allowed = Q(**{f'{prefix}audience': ''})
    profile = getattr(user, 'profile', None) if user.is_authenticated else None
    if user.is_authenticated and hasattr(user, 'lecture_guest'):
        allowed |= Q(**{f'{prefix}audience__contains': ',lecture_guest,'})   # 특강 코드로 입장한 학생
    elif profile and profile.is_approved:
        if profile.user_type in ('teacher', 'medulab_teacher'):
            # 담당 특강 코드의 과정은 특강 입장 학생과 같은 내용을 볼 수 있다
            taught = list(user.lecture_codes_taught.values_list('program_id', flat=True))
            if taught:
                allowed |= (Q(**{f'{prefix}audience__contains': ',lecture_guest,'})
                            & Q(**{f'{prefix}chapter__program_id__in': taught}))
        kind = 'teacher' if profile.user_type == 'medulab_teacher' else profile.user_type
        allowed |= Q(**{f'{prefix}audience__contains': f',{kind},'})
    return Q(**{f'{prefix}is_hidden': False}) & allowed


def visible_items(queryset, user):
    """목록에 보여 줄 항목"""
    return queryset if can_see_hidden(user) else queryset.filter(open_to(user))


class HiddenItemMiddleware:
    """주소를 직접 입력하거나 채점·제출 요청을 보내도 공개 대상이 아닌 항목에는 접근할 수 없게 막는다."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not view_func.__module__.startswith('courses.') or can_see_hidden(request.user):
            return None
        item_id = view_kwargs.get('item_id')
        if item_id is None and request.method == 'POST':
            item_id = request.POST.get('item_id')   # 채점 API
        sub_id = view_kwargs.get('sub_question_id')
        targets = Q()
        if str(item_id).isdigit():
            targets |= Q(id=item_id)
        if sub_id is not None:
            targets |= Q(sub_questions__id=sub_id)
        if targets and Item.objects.filter(targets).exclude(
                id__in=Item.objects.filter(open_to(request.user)).values('id')).exists():
            raise Http404('공개되지 않은 항목입니다.')
        return None

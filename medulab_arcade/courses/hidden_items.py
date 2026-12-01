"""비공개 항목(Item.is_hidden)은 관리자에게만 보인다."""
from django.http import Http404

from .models import Item


def can_see_hidden(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser)


class HiddenItemMiddleware:
    """주소를 직접 입력하거나 채점·제출 요청을 보내도 비공개 항목에는 접근할 수 없게 막는다."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not view_func.__module__.startswith('courses.') or can_see_hidden(request.user):
            return None
        hidden = Item.objects.filter(is_hidden=True)
        item_id = view_kwargs.get('item_id')
        if item_id is None and request.method == 'POST':
            item_id = request.POST.get('item_id')   # 채점 API
        sub_id = view_kwargs.get('sub_question_id')
        if ((str(item_id).isdigit() and hidden.filter(id=item_id).exists())
                or (sub_id is not None and hidden.filter(sub_questions__id=sub_id).exists())):
            raise Http404('비공개 항목입니다.')
        return None

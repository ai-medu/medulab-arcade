"""수강신청(·문제 풀이) 권한 : 어떤 회원 유형이 교육 프로그램을 신청하고 풀 수 있는지 관리자가 정한다."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from arcade.models import UserProfile

from .models import CourseAccessSetting


def allowed_labels():
    labels = dict(UserProfile.USER_TYPE_CHOICES)
    allowed = CourseAccessSetting.allowed_types()
    return [labels[code] for code, _ in UserProfile.USER_TYPE_CHOICES if code in allowed]


def denied_message():
    names = ', '.join(allowed_labels()) or '관리자'
    return f'수강신청과 문제 풀이는 {names}만 이용할 수 있어요.'


def permission_rows():
    """관리자 설정 창에 보여 줄 회원 유형 목록 (현재 허용 여부와 회원 수 포함)"""
    allowed = CourseAccessSetting.allowed_types()
    counts = {}
    for code in UserProfile.objects.values_list('user_type', flat=True):
        counts[code] = counts.get(code, 0) + 1
    return [{'code': code, 'label': label, 'checked': code in allowed, 'count': counts.get(code, 0),
             'needs_approval': code in UserProfile.FULL_ACCESS_TYPES}
            for code, label in UserProfile.USER_TYPE_CHOICES]


@login_required
@user_passes_test(lambda u: u.is_staff or u.is_superuser)
@require_POST
def apply_permission_save(request):
    valid = {code for code, _ in UserProfile.USER_TYPE_CHOICES}
    chosen = [code for code, _ in UserProfile.USER_TYPE_CHOICES if code in set(request.POST.getlist('types')) & valid]
    setting, _ = CourseAccessSetting.objects.get_or_create(pk=1)
    setting.apply_types = chosen
    setting.save()
    labels = dict(UserProfile.USER_TYPE_CHOICES)
    messages.success(request, '수강신청 권한을 저장했어요: ' + (', '.join(labels[c] for c in chosen) or '관리자만'))
    return redirect('student_course_list')

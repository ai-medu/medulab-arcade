"""수강신청(·문제 풀이) 권한 : 어떤 회원 유형이 교육 프로그램을 신청하고 풀 수 있는지 관리자가 정한다."""
from django.contrib import messages
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from arcade.models import UserProfile

from .models import CourseAccessSetting, Item, LearningProgram


def allowed_labels():
    labels = dict(UserProfile.USER_TYPE_CHOICES)
    allowed = CourseAccessSetting.allowed_types()
    return [labels[code] for code, _ in UserProfile.USER_TYPE_CHOICES if code in allowed]


def denied_message():
    names = ', '.join(allowed_labels()) or '관리자'
    return f'수강신청과 문제 풀이는 {names}만 이용할 수 있어요.'


def permission_rows():
    """관리자 설정 창에 보여 줄 회원 유형 목록 (허용 여부, 신청 가능한 과정, 회원 수 포함)"""
    allowed = CourseAccessSetting.allowed_types()
    counts = {}
    for code in UserProfile.objects.values_list('user_type', flat=True):
        counts[code] = counts.get(code, 0) + 1
    programs = list(LearningProgram.objects.filter(is_active=True).order_by('program_type__order', 'name')
                    .values('id', 'name'))
    rows = []
    for code, label in UserProfile.USER_TYPE_CHOICES:
        ids = CourseAccessSetting.allowed_programs(code)
        rows.append({
            'code': code, 'label': label, 'checked': code in allowed, 'count': counts.get(code, 0),
            'needs_approval': code in UserProfile.FULL_ACCESS_TYPES,
            'scope': 'all' if ids is None else 'some',
            'programs': [{'id': p['id'], 'name': p['name'], 'checked': ids is not None and p['id'] in ids}
                         for p in programs],
        })
    return rows


def program_allowed(profile, program_id):
    """이 회원이 이 과정을 신청·학습할 수 있는가 (회원 유형별 과정 제한만 본다)"""
    ids = CourseAccessSetting.allowed_programs(profile.user_type)
    return ids is None or program_id in ids


def program_denied_message(profile):
    ids = CourseAccessSetting.allowed_programs(profile.user_type)
    names = list(LearningProgram.objects.filter(id__in=ids or []).order_by('name').values_list('name', flat=True))
    label = dict(UserProfile.USER_TYPE_CHOICES).get(profile.user_type, '이 회원 유형')
    return f"{label}은(는) 이 과정을 신청할 수 없어요." + (f" (가능한 과정: {', '.join(names)})" if names else '')


GUARDED = {'student_course_apply', 'item_page', 'mission_save', 'robot_quiz', 'robot_mission', 'robot_asset',
           'submit_olympiad_answer', 'sub_question_page', 'submit_sub_answer', 'submit_exam', 'start_ppt_exam',
           'submit_ppt_exam', 'grade_code', 'trace_code', 'mock_submit'}


def _program_of(request, kwargs):
    if kwargs.get('program_id') is not None:
        return kwargs['program_id']
    item_id = kwargs.get('item_id')
    if item_id is None and request.method == 'POST':
        item_id = request.POST.get('item_id')
    if str(item_id).isdigit():
        return Item.objects.filter(id=item_id).values_list('chapter__program_id', flat=True).first()
    if kwargs.get('sub_question_id') is not None:
        return (Item.objects.filter(sub_questions__id=kwargs['sub_question_id'])
                .values_list('chapter__program_id', flat=True).first())
    return None


def is_lecture_teacher_for(request, kwargs):
    """승인된 강사가 담당 특강 코드의 과정을 열어 보는 요청인가 (수강신청 권한과 무관하게 허용)"""
    user = request.user
    profile = getattr(user, 'profile', None) if user.is_authenticated else None
    if not profile or not profile.is_approved or profile.user_type not in ('teacher', 'medulab_teacher'):
        return False
    program_id = _program_of(request, kwargs)
    if program_id is None and kwargs.get('chapter_id') is not None:
        from .models import Chapter
        program_id = Chapter.objects.filter(id=kwargs['chapter_id']).values_list('program_id', flat=True).first()
    return program_id is not None and user.lecture_codes_taught.filter(program_id=program_id).exists()


class ProgramAccessMiddleware:
    """관리자가 회원 유형별로 정한 '신청·학습 가능한 과정' 밖의 과정은 열지도, 신청하지도, 제출하지도 못하게 막는다."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        match = request.resolver_match
        if (not user.is_authenticated or not match or match.url_name not in GUARDED
                or user.is_staff or user.is_superuser or getattr(request, 'lecture_guest', None)):
            return None
        profile = getattr(user, 'profile', None)
        if not profile:
            return None
        program_id = _program_of(request, view_kwargs)
        if program_id is None or program_allowed(profile, program_id):
            return None
        message = program_denied_message(profile)
        if request.path.startswith('/courses/api/') or request.method == 'POST' and match.url_name == 'mission_save':
            return JsonResponse({'error': message}, status=403)
        messages.warning(request, message)
        return redirect('student_course_list')


@login_required
@user_passes_test(lambda u: u.is_staff or u.is_superuser)
@require_POST
def apply_permission_save(request):
    valid = {code for code, _ in UserProfile.USER_TYPE_CHOICES}
    chosen = [code for code, _ in UserProfile.USER_TYPE_CHOICES if code in set(request.POST.getlist('types')) & valid]
    labels = dict(UserProfile.USER_TYPE_CHOICES)
    program_ids = set(LearningProgram.objects.values_list('id', flat=True))
    rules, summary = {}, []
    for code in chosen:
        if request.POST.get(f'scope_{code}') == 'some':
            ids = sorted({int(i) for i in request.POST.getlist(f'programs_{code}') if i.isdigit()} & program_ids)
            if not ids:
                messages.warning(request, f'{labels[code]}: 신청할 수 있는 과정을 하나 이상 골라 주세요. (저장하지 않았어요)')
                return redirect('student_course_list')
            rules[code] = ids
            summary.append(f'{labels[code]}(과정 {len(ids)}개)')
        else:
            summary.append(labels[code])
    setting, _ = CourseAccessSetting.objects.get_or_create(pk=1)
    setting.apply_types = chosen
    setting.program_rules = rules
    setting.save()
    messages.success(request, '수강신청 권한을 저장했어요: ' + (', '.join(summary) or '관리자만'))
    return redirect('student_course_list')

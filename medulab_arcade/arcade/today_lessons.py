"""첫 화면 상단의 '오늘의 수업'.

관리자는 오늘 있는 모든 수업·특강과 열려 있는 교과연계탐구 수업을, 강사회원은 자신에게 배치된 것만 모은다.
수업(정규) = 오늘 요일에 수업이 있는 반, 특강 = 오늘 일정이 겹치는 입장 코드, 교과연계탐구 = 배치된(열려 있는) 수업.
"""
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from courses.models import LectureCode

from .models import InquiryCourse, SchoolClass

TEACHER_TYPES = ('teacher', 'medulab_teacher', 'medulab_staff')
MAX_INQUIRY = 12


def _role(user):
    if not user.is_authenticated:
        return None
    if user.is_staff:
        return 'staff'
    profile = getattr(user, 'profile', None)
    if profile is not None and profile.user_type in TEACHER_TYPES:
        return 'teacher'
    return None


def today_lessons(user):
    role = _role(user)
    if not role:
        return []
    now = timezone.localtime()
    today = now.date()
    weekday_code = {0: '1', 1: '2', 2: '3', 3: '4', 4: '5', 5: '6', 6: '0'}[today.weekday()]
    items = []

    classes = SchoolClass.objects.filter(is_active=True)
    codes = LectureCode.objects.filter(is_active=True, start_at__date__lte=today, end_at__date__gte=today)
    courses = InquiryCourse.objects.filter(is_open=True)
    if role == 'staff':
        # 관리자에게는 반이 많으니, 강사가 배치됐거나 오늘 학생이 들어온 탐구 수업만 보인다.
        courses = courses.filter(Q(instructors__isnull=False) | Q(students__last_seen__date=today))
    if role == 'teacher':
        classes = classes.filter(teacher=user)
        codes = codes.filter(teachers=user)
        courses = courses.filter(instructors=user)

    for c in classes.order_by('start_time', 'name'):
        if weekday_code not in (c.days_of_week.split(',') if c.days_of_week else []):
            continue
        when = ''
        if c.start_time:
            when = c.start_time.strftime('%H:%M') + (f' ~ {c.end_time.strftime("%H:%M")}' if c.end_time else '')
        items.append({'kind': '수업', 'icon': '🏫', 'title': c.name, 'meta': when,
                      'url': reverse('my_report'), 'sort': (0, when)})
    for code in codes.select_related('program').order_by('start_at').distinct():
        start, end = timezone.localtime(code.start_at), timezone.localtime(code.end_at)
        when = f'{start:%H:%M} ~ {end:%H:%M}' if start.date() == end.date() else f'{start:%m/%d %H:%M} ~ {end:%m/%d %H:%M}'
        items.append({'kind': '특강', 'icon': '🎟️', 'title': code.program.name, 'meta': f'{code.code} · {when}',
                      'url': reverse('lecture_code_detail', args=[code.pk]), 'sort': (1, f'{start:%H:%M}')})
    for course in courses.order_by('title', 'grade', 'class_no').distinct()[:MAX_INQUIRY]:
        items.append({'kind': '교과연계탐구', 'icon': '📚', 'title': course.label, 'meta': '학생 작성 현황',
                      'url': reverse('inquiry_course', args=[course.pk]), 'sort': (2, '')})
    items.sort(key=lambda i: i['sort'])
    return items

"""강사회원(teacher / medulab_teacher)용 '강사 리포트'.

관리자가 수업의 '담당 강사'로 지정한 반의 학생 출석·수업 현황만 보여 준다.
강사회원은 누구나 가입해 바로 승인되는 유형이므로, 담당으로 지정되지 않은 반이나
학생의 연락처·학부모·수업료 같은 정보는 절대 내보내지 않는다 (학생 이름과 출석만).
"""
from django.db.models import Count
from django.shortcuts import render
from django.utils import timezone

from courses.models import LectureCode

from .models import Attendance, ClassEnrollment, InquiryCourse, SchoolClass

TEACHER_TYPES = ('teacher', 'medulab_teacher')


def _student_name(user):
    profile = getattr(user, 'profile', None)
    name = ''
    if profile is not None:
        name = (profile.real_name or profile.nickname or '').strip()
    return name or '이름 없음'


def teacher_report(request):
    user = request.user
    today = timezone.localdate()
    month_start = today.replace(day=1)
    weekday_code = {0: '1', 1: '2', 2: '3', 3: '4', 4: '5', 5: '6', 6: '0'}[today.weekday()]

    classes = list(SchoolClass.objects.filter(teacher=user, is_active=True))
    class_ids = [c.id for c in classes]
    enrollments = ClassEnrollment.objects.filter(
        school_class_id__in=class_ids, is_active=True,
    ).select_related('student__profile')

    student_ids = {e.student_id for e in enrollments}
    today_records = {
        a.user_id: a for a in Attendance.objects.filter(user_id__in=student_ids, date=today)
    }
    month_counts = {}
    for a in Attendance.objects.filter(
        user_id__in=student_ids, date__gte=month_start, date__lte=today,
        attendance_type__in=(Attendance.TYPE_PRESENT, Attendance.TYPE_MAKEUP),
    ):
        month_counts[a.user_id] = month_counts.get(a.user_id, 0) + 1

    by_class = {c.id: [] for c in classes}
    for e in enrollments:
        record = today_records.get(e.student_id)
        by_class[e.school_class_id].append({
            'name': _student_name(e.student),
            'today': record.get_attendance_type_display() if record else '',
            'arrived': bool(record and record.attendance_type != Attendance.TYPE_PLANNED),
            'month_count': month_counts.get(e.student_id, 0),
        })

    cards = []
    arrived_total = 0
    student_total = 0
    for c in classes:
        rows = sorted(by_class[c.id], key=lambda r: r['name'])
        arrived = sum(1 for r in rows if r['arrived'])
        arrived_total += arrived
        student_total += len(rows)
        cards.append({
            'school_class': c,
            'is_today': weekday_code in (c.days_of_week.split(',') if c.days_of_week else []),
            'students': rows,
            'arrived': arrived,
        })

    # 특강 입장 코드: 관리자가 담당 강사로 배정한 코드만 (학생 이름은 내보내지 않고 입장 인원만)
    lecture_codes = list(
        LectureCode.objects.filter(teachers=user).select_related('program')
        .annotate(guest_count=Count('guests')).order_by('-start_at', 'id')
    )

    # 교과연계탐구: 관리자가 담당 강사로 배치한 수업 (학생 수만 보여 주고 이름은 수업 화면에서 본다)
    inquiry_courses = list(
        InquiryCourse.objects.filter(instructors=user)
        .annotate(student_count=Count('students', distinct=True)).order_by('title', 'grade', 'class_no')
    )

    return render(request, 'arcade/teacher_report.html', {
        'cards': cards,
        'inquiry_courses': inquiry_courses,
        'lecture_codes': lecture_codes,
        'today': today,
        'class_count': len(classes),
        'student_total': student_total,
        'arrived_total': arrived_total,
    })

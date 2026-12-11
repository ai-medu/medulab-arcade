"""AI활용 교과연계탐구: 학생 입장(학년·반 + 비밀번호), 서버 자동 저장, 강사 화면.

수업 한 개는 한 학교의 한 반이다. 학생은 계정 없이 학년·반·번호·이름·4자리 비밀번호로 들어오고, 누구인지는 세션에 담는다. 강사 화면은 관리자, 그 반에 배치된 강사회원, 또는 배치된 외부 강사(이름 + 비밀번호)가 연다.
"""
import io
import json
import secrets
from datetime import timedelta
from functools import wraps

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.http import require_POST

from .models import InquiryCourse, InquiryExternalTeacher, InquiryImage, InquiryStudent

GRADES = ['중1', '중2', '중3', '고1', '고2', '고3']
STUDENT_KEY = 'inquiry_student'
TEACHER_KEY = 'inquiry_external_teachers'
FLASH_KEY = 'inquiry_flash'
TEACHER_TYPES = ('teacher', 'medulab_teacher', 'medulab_staff')

MAX_STUDENTS_PER_COURSE = 100
MAX_CLASS_NO = 30
MIN_PASSWORD = 6
MAX_DATA_BYTES = 300 * 1024
MAX_IMAGE_BYTES = 6 * 1024 * 1024
MAX_IMAGE_PIXELS = 30_000_000
IMAGE_SLOTS = {'slide': 16, 'result': 4}
MAX_FAILS = 5
LOCK_TIME = timedelta(minutes=5)
ONLINE_WINDOW = timedelta(seconds=90)   # 학생 화면이 30초마다 알려 온다


def _pin_hash(student, pin):
    # 4자리 비밀번호는 느린 해시로도 지켜지지 않고, 백여 명이 한꺼번에 입장하면 서버(1코어)가 밀린다.
    # SECRET_KEY 를 섞은 HMAC 으로 저장하고, 무차별 대입은 잠금으로 막는다.
    value = f'{student.pin_salt}:{pin}'
    return salted_hmac('inquiry.pin', value, algorithm='sha256').hexdigest()


def _set_pin(student, pin):
    student.pin_salt = student.pin_salt or secrets.token_hex(16)
    student.pin_hash = _pin_hash(student, pin)


def current_student(request):
    pk = request.session.get(STUDENT_KEY)
    if not pk:
        return None
    return InquiryStudent.objects.select_related('course').filter(pk=pk).first()


# ── 학생 ──────────────────────────────────────────────

def subject_inquiry(request):
    """들어온 학생에게는 활동 화면, ?solo=1 은 저장하지 않는 연습 화면, 그 밖에는 입장 화면.

    선생님은 ?solo=1 로 활동 화면을 둘러보고 예시 입력을 쓸 수 있다.
    """
    solo = bool(request.GET.get('solo'))
    teacher = _is_inquiry_teacher(request)
    student = current_student(request)
    if student and not (solo and teacher):
        images = [_image_info(img) for img in student.images.all()]
        return render(request, 'arcade/subject_inquiry.html', {
            'inquiry_student': student, 'show_example': _is_staff(request),
            'inquiry_boot': {
                'id': student.pk, 'rev': student.rev, 'data': student.data, 'images': images,
                'grade': student.grade, 'classNo': student.class_no,
                'number': student.number, 'name': student.name,
            },
        })
    if solo:
        return render(request, 'arcade/subject_inquiry.html', {
            'inquiry_teacher': teacher, 'show_example': teacher,
        })
    return _entry_page(request)


def _entry_page(request, form=None, error=''):
    titles = (InquiryCourse.objects.filter(is_open=True)
              .order_by('title').values_list('title', flat=True).distinct())
    return render(request, 'arcade/inquiry_entry.html', {
        'grades': GRADES, 'titles': list(titles), 'form': form or {}, 'error': error,
    })


@require_POST
def enter(request):
    form = {k: request.POST.get(k, '').strip() for k in ('title', 'grade', 'class_no', 'number', 'name', 'pin')}

    def fail(message):
        return _entry_page(request, {**form, 'pin': ''}, message)

    name = ' '.join(form['name'].split())
    try:
        class_no, number = int(form['class_no']), int(form['number'])
    except ValueError:
        return fail('반과 번호는 숫자로 적어 주세요.')
    if form['grade'] not in GRADES or not 1 <= class_no <= MAX_CLASS_NO or not 1 <= number <= 60:
        return fail('학년·반·번호를 다시 확인해 주세요.')
    if not 1 <= len(name) <= 20:
        return fail('이름을 적어 주세요.')
    pin = form['pin']
    # 비밀번호는 적어도 되고 안 적어도 된다. 적으면 숫자 4자리여야 하고, 그 학생의 기록이 보호된다.
    if pin and not (len(pin) == 4 and pin.isascii() and pin.isdigit()):
        return fail('비밀번호는 비워 두거나 숫자 4자리로 적어 주세요.')

    # 학년·반만으로는 다른 학교 수업에 들어갈 수 있어, 수업 이름(학교)까지 맞아야 한다.
    if not form['title']:
        return fail('수업 이름(학교)을 골라 주세요.')
    course = InquiryCourse.objects.filter(
        is_open=True, title=form['title'], grade=form['grade'], class_no=class_no).first()
    if not course:
        return fail(f"지금 {form['title']} {form['grade']} {class_no}반은 들어갈 수 없어요. 선생님께 말해 주세요.")

    key = {'course': course, 'grade': form['grade'], 'class_no': class_no, 'number': number}
    student = InquiryStudent.objects.filter(**key).first()
    if student is None:
        if course.students.count() >= MAX_STUDENTS_PER_COURSE:
            return fail('이 수업은 인원이 가득 찼어요. 선생님께 말해 주세요.')
        student = InquiryStudent(name=name, **key)
        if pin:
            _set_pin(student, pin)
        try:
            with transaction.atomic():
                student.save()
        except IntegrityError:
            return fail('방금 같은 번호로 입장한 사람이 있어요. 번호를 확인하고 다시 눌러 주세요.')
    else:
        now = timezone.now()
        if student.locked_until and student.locked_until > now:
            return fail('여러 번 틀려서 5분 동안 잠겼어요. 잠시 뒤에 다시 하거나 선생님께 말해 주세요.')
        # 비밀번호가 정해져 있는 학생은 비밀번호를 맞게 적어야 하고, 정해 둔 적 없는 학생은 이름만 맞으면 들어온다.
        pin_ok = not student.pin_hash or (bool(pin) and constant_time_compare(student.pin_hash, _pin_hash(student, pin)))
        if student.name != name or not pin_ok:
            student.pin_fail_count += 1
            if student.pin_fail_count >= MAX_FAILS:
                student.pin_fail_count, student.locked_until = 0, now + LOCK_TIME
            student.save(update_fields=['pin_fail_count', 'locked_until'])
            return fail('이름이나 비밀번호가 처음 입장할 때와 달라요. 번호도 확인해 주세요. (비밀번호를 정해 둔 학생은 꼭 적어야 해요.)')
        if pin:
            _set_pin(student, pin)   # 강사가 초기화했거나 정해 둔 적 없으면 이번 것이 새 비밀번호
        student.pin_fail_count, student.locked_until = 0, None

    student.last_seen = timezone.now()
    student.save()
    request.session[STUDENT_KEY] = student.pk
    return redirect('subject_inquiry')


@require_POST
def leave(request):
    request.session.pop(STUDENT_KEY, None)
    return redirect('subject_inquiry')


def _student_api(view):
    """보낸 화면의 학생과 세션의 학생이 같을 때만 받는다 (공용 PC 에서 다른 학생 탭이 덮어쓰지 못하게)."""
    @wraps(view)
    def wrapper(request):
        payload = request.POST
        if request.content_type == 'application/json':
            if len(request.body) > MAX_DATA_BYTES:
                return JsonResponse({'ok': False, 'error': 'too_large'}, status=413)
            try:
                payload = json.loads(request.body)
                assert isinstance(payload, dict)
            except (ValueError, AssertionError):
                return JsonResponse({'ok': False, 'error': 'bad_request'}, status=400)
        student = current_student(request)
        if not student or str(student.pk) != str(payload.get('student')):
            return JsonResponse({'ok': False, 'error': 'signed_out'}, status=401)
        return view(request, student, payload)
    return require_POST(wrapper)


def _count_filled(fields):
    """(활동지에 적은 칸, 보고서에 적은 칸). 이름·번호처럼 자동으로 채워지는 칸은 뺀다."""
    auto = {'rpGrade', 'rpClass', 'rpNumber', 'rpName'}
    keys = [k for k, v in fields.items() if str(v).strip() and k not in auto]
    report = sum(1 for k in keys if k.startswith('rp'))
    sheet = sum(1 for k in keys if not k.startswith(('rp', 'sl')))
    return sheet, report


@_student_api
def save(request, student, payload):
    data = payload.get('data')
    if not isinstance(data, dict) or not isinstance(data.get('fields'), dict):
        return JsonResponse({'ok': False, 'error': 'bad_request'}, status=400)
    try:
        rev = int(payload.get('rev'))
        step = min(max(int(data.get('step') or 1), 1), 7)
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'bad_request'}, status=400)

    sheet, report = _count_filled(data['fields'])
    # 다른 컴퓨터에서 먼저 저장했으면 덮어쓰지 않는다.
    updated = InquiryStudent.objects.filter(pk=student.pk, rev=rev).update(
        data=data, rev=rev + 1, step=step, sheet_filled=sheet, report_filled=report,
        last_seen=timezone.now())
    if not updated:
        return JsonResponse({'ok': False, 'error': 'conflict'}, status=409)
    return JsonResponse({'ok': True, 'rev': rev + 1})


@_student_api
def ping(request, student, payload):
    InquiryStudent.objects.filter(pk=student.pk).update(last_seen=timezone.now())
    return JsonResponse({'ok': True, 'rev': student.rev})


def _image_info(img):
    url = reverse('inquiry_image', args=[img.pk])
    return {'kind': img.kind, 'slot': img.slot, 'url': f'{url}?v={int(img.uploaded_at.timestamp())}'}


def _slot_from(payload):
    kind = payload.get('kind')
    try:
        slot = int(payload.get('slot'))
    except (TypeError, ValueError):
        return None, None
    if kind not in IMAGE_SLOTS or not 1 <= slot <= IMAGE_SLOTS[kind]:
        return None, None
    return kind, slot


def _to_jpeg(upload):
    """실제 그림 파일인지 확인하고, 크기를 줄여 JPEG 로 다시 만든다(촬영 위치 같은 부가 정보 제거)."""
    from PIL import Image
    try:
        with Image.open(upload) as img:
            if img.format not in ('JPEG', 'PNG', 'WEBP') or img.width * img.height > MAX_IMAGE_PIXELS:
                return None
            img.thumbnail((1600, 1600))
            if img.mode != 'RGB':
                rgba = img.convert('RGBA')
                flat = Image.new('RGB', rgba.size, 'white')
                flat.paste(rgba, mask=rgba.getchannel('A'))
                img = flat
            out = io.BytesIO()
            img.save(out, 'JPEG', quality=85)
    except Exception:   # 깨진 파일은 종류가 다양한 예외를 낸다
        return None
    return out.getvalue()


@_student_api
def upload_image(request, student, payload):
    kind, slot = _slot_from(payload)
    upload = request.FILES.get('image')
    if not kind or not upload or upload.size > MAX_IMAGE_BYTES:
        return JsonResponse({'ok': False, 'error': 'bad_request'}, status=400)
    content = _to_jpeg(upload)
    if content is None:
        return JsonResponse({'ok': False, 'error': 'not_image'}, status=400)

    img = InquiryImage.objects.filter(student=student, kind=kind, slot=slot).first()
    if img:
        img.image.delete(save=False)
    else:
        img = InquiryImage(student=student, kind=kind, slot=slot)
    img.image.save('image.jpg', ContentFile(content), save=False)
    img.save()
    InquiryStudent.objects.filter(pk=student.pk).update(last_seen=timezone.now())
    return JsonResponse({'ok': True, 'image': _image_info(img)})


@_student_api
def delete_image(request, student, payload):
    kind, slot = _slot_from(payload)
    if not kind:
        return JsonResponse({'ok': False, 'error': 'bad_request'}, status=400)
    for img in InquiryImage.objects.filter(student=student, kind=kind, slot=slot):
        img.delete()
    return JsonResponse({'ok': True})


def image(request, pk):
    img = get_object_or_404(InquiryImage.objects.select_related('student__course'), pk=pk)
    student = current_student(request)
    if not (student and student.pk == img.student_id) and not can_manage(request, img.student.course):
        return HttpResponseForbidden('볼 수 없는 그림이에요.')
    try:
        response = FileResponse(img.image.open('rb'), content_type='image/jpeg')
    except FileNotFoundError:
        raise Http404
    response['Cache-Control'] = 'private, max-age=3600'
    return response


# ── 강사 ──────────────────────────────────────────────

def _is_teacher_account(user):
    profile = getattr(user, 'profile', None)
    return bool(user.is_authenticated and profile and profile.user_type in TEACHER_TYPES
                and profile.is_approved)


def _is_staff(request):
    return bool(request.user.is_authenticated and request.user.is_staff)


def _password_stamp(teacher):
    # 세션에 함께 담아, 비밀번호를 바꾸면 이전에 들어온 사람은 다시 입력해야 한다.
    return salted_hmac('inquiry.teacher', teacher.password).hexdigest()


def _external_ids(request):
    """이 화면에 들어와 있는 외부 강사들의 pk."""
    stamps = request.session.get(TEACHER_KEY, {})
    if not stamps:
        return []
    return [t.pk for t in InquiryExternalTeacher.objects.filter(pk__in=[int(k) for k in stamps])
            if constant_time_compare(stamps[str(t.pk)], _password_stamp(t))]


def _is_inquiry_teacher(request):
    """관리자, 승인된 강사회원, 들어와 있는 외부 강사."""
    return _is_staff(request) or _is_teacher_account(request.user) or bool(_external_ids(request))


def can_manage(request, course):
    if _is_staff(request):
        return True
    if _is_teacher_account(request.user) and course.instructors.filter(pk=request.user.pk).exists():
        return True
    ids = _external_ids(request)
    return bool(ids) and course.external_teachers.filter(pk__in=ids).exists()


def _sorted_courses(courses):
    return sorted(courses, key=lambda c: (
        c.title, GRADES.index(c.grade) if c.grade in GRADES else -1, c.class_no))


def _my_courses(request):
    qs = InquiryCourse.objects.annotate(student_count=Count('students'))
    if not _is_staff(request):
        mine = Q(external_teachers__in=_external_ids(request))
        if _is_teacher_account(request.user):
            mine |= Q(instructors=request.user)
        qs = qs.filter(pk__in=InquiryCourse.objects.filter(mine).values('pk'))
    return _sorted_courses(qs.prefetch_related('instructors__profile', 'external_teachers'))


def _teacher_accounts():
    return User.objects.filter(
        profile__user_type__in=TEACHER_TYPES, profile__is_approved=True, is_active=True,
    ).select_related('profile').order_by('profile__real_name', 'username')


def teacher_home(request, error=None):
    is_staff = _is_staff(request)
    flash = request.session.pop(FLASH_KEY, {})
    courses = _my_courses(request)
    external = InquiryExternalTeacher.objects.filter(pk__in=_external_ids(request))
    external_names = ', '.join(t.name for t in external)
    return render(request, 'arcade/inquiry_teacher.html', {
        'courses': courses, 'is_staff': is_staff, 'grades': GRADES, 'external_names': external_names,
        'is_teacher': _is_inquiry_teacher(request),
        # 이미 들어와 볼 반이 있는 사람에게는 외부 강사 입력칸을 보이지 않는다.
        'show_login': not is_staff and not external_names and not courses,
        'error': error or flash.get('error'), 'notice': flash.get('notice'),
        'teachers': _teacher_accounts() if is_staff else [],
    })


def _back(request, **flash):
    """안내를 남기고 선생님 화면으로 돌아간다 (새로고침해도 다시 실행되지 않게)."""
    request.session[FLASH_KEY] = flash
    return redirect('inquiry_teacher')


def _clean_name(value, limit):
    return ' '.join(value.split())[:limit]


@require_POST
def teacher_login(request):
    """계정 없는 외부 강사: 관리자가 배치하면서 정해 준 이름 + 비밀번호."""
    name = _clean_name(request.POST.get('name', ''), 20)
    password = request.POST.get('password', '')
    teacher = InquiryExternalTeacher.objects.filter(name=name).first()
    wrong = '이름이나 비밀번호가 맞지 않아요.'
    if not teacher:
        return teacher_home(request, error=wrong)
    now = timezone.now()
    if teacher.locked_until and teacher.locked_until > now:
        return teacher_home(request, error='여러 번 틀려서 5분 동안 잠겼어요.')
    if not check_password(password, teacher.password):
        teacher.fail_count += 1
        if teacher.fail_count >= MAX_FAILS:
            teacher.fail_count, teacher.locked_until = 0, now + LOCK_TIME
        teacher.save(update_fields=['fail_count', 'locked_until'])
        return teacher_home(request, error=wrong)
    teacher.fail_count, teacher.locked_until = 0, None
    teacher.save(update_fields=['fail_count', 'locked_until'])
    allowed = dict(request.session.get(TEACHER_KEY, {}))
    allowed[str(teacher.pk)] = _password_stamp(teacher)
    request.session[TEACHER_KEY] = allowed
    return redirect('inquiry_teacher')


@require_POST
def teacher_logout(request):
    """외부 강사 나가기 (여럿이 쓰는 컴퓨터에서)."""
    request.session.pop(TEACHER_KEY, None)
    return redirect('inquiry_teacher')


def _staff_only(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not _is_staff(request):
            return HttpResponseForbidden('관리자만 할 수 있어요.')
        return view(request, *args, **kwargs)
    return require_POST(wrapper)


def _int_in(value, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if low <= number <= high else None


def _drop_unused_teachers():
    InquiryExternalTeacher.objects.filter(courses__isnull=True).delete()


@_staff_only
def course_create(request):
    """수업 이름 + 학년 + 반 개수 → 1반부터 그 개수만큼 만든다."""
    title = _clean_name(request.POST.get('title', ''), 60)
    grade = request.POST.get('grade', '')
    count = _int_in(request.POST.get('count'), 1, MAX_CLASS_NO)
    if not title or grade not in GRADES or not count:
        return _back(request, error=f'수업 이름, 학년, 반 개수(1~{MAX_CLASS_NO})를 확인해 주세요.')
    have = set(InquiryCourse.objects.filter(title=title, grade=grade).values_list('class_no', flat=True))
    new = [InquiryCourse(title=title, grade=grade, class_no=n) for n in range(1, count + 1) if n not in have]
    if not new:
        return _back(request, error=f'{title} {grade} 1~{count}반은 이미 모두 있어요.')
    InquiryCourse.objects.bulk_create(new)
    skipped = f' (이미 있던 {count - len(new)}개 반은 그대로)' if len(new) < count else ''
    return _back(request, notice=f'{title} {grade} 반 {len(new)}개를 만들었어요.{skipped}')


@_staff_only
def course_update(request, pk):
    course = get_object_or_404(InquiryCourse, pk=pk)
    title = _clean_name(request.POST.get('title', ''), 60)
    grade = request.POST.get('grade', '')
    class_no = _int_in(request.POST.get('class_no'), 1, MAX_CLASS_NO)
    if not title or grade not in GRADES or not class_no:
        return _back(request, error='저장하지 않았어요. 수업 이름, 학년, 반을 확인해 주세요.')
    if InquiryCourse.objects.filter(title=title, grade=grade, class_no=class_no).exclude(pk=pk).exists():
        return _back(request, error=f'저장하지 않았어요. {title} {grade} {class_no}반이 이미 있어요.')
    course.title, course.grade, course.class_no = title, grade, class_no
    course.is_open = bool(request.POST.get('is_open'))
    with transaction.atomic():
        course.save()
        course.students.update(grade=grade, class_no=class_no)   # 학생도 바뀐 학년·반으로 들어온다
    return _back(request, notice=f'{course.label} 저장했어요.')


def _selected_courses(request):
    ids = [i for i in request.POST.getlist('courses') if i.isdigit()]
    return list(InquiryCourse.objects.filter(pk__in=ids))


@_staff_only
def courses_delete(request):
    courses = _selected_courses(request)
    if not courses:
        return _back(request, error='지울 반을 먼저 골라 주세요.')
    InquiryCourse.objects.filter(pk__in=[c.pk for c in courses]).delete()
    _drop_unused_teachers()
    return _back(request, notice=f'{len(courses)}개 반을 지웠어요.')


@_staff_only
def courses_open(request):
    """고른 반들의 학생 입장을 켜거나 끈다."""
    courses = _selected_courses(request)
    if not courses:
        return _back(request, error='학생 입장을 바꿀 반을 먼저 골라 주세요.')
    is_open = request.POST.get('is_open') == '1'
    InquiryCourse.objects.filter(pk__in=[c.pk for c in courses]).update(is_open=is_open)
    target = courses[0].label if len(courses) == 1 else f'{len(courses)}개 반'
    return _back(request, notice=f"{target}의 학생 입장을 {'켰' if is_open else '껐'}어요.")


@_staff_only
def courses_assign(request):
    """고른 반들에 강사를 더 배치한다 (원래 배치된 강사는 그대로)."""
    courses = _selected_courses(request)
    if not courses:
        return _back(request, error='강사를 배치할 반을 먼저 골라 주세요.')
    ids = [i for i in request.POST.getlist('instructors') if i.isdigit()]
    accounts = list(_teacher_accounts().filter(pk__in=ids))
    name = _clean_name(request.POST.get('external_name', ''), 20)
    password = request.POST.get('external_password', '').strip()
    external, changed = None, False
    if name or password:
        if not name:
            return _back(request, error='외부 강사 이름을 적어 주세요.')
        external = InquiryExternalTeacher.objects.filter(name=name).first()
        if password and len(password) < MIN_PASSWORD:
            return _back(request, error=f'외부 강사 비밀번호는 {MIN_PASSWORD}자 이상으로 정해 주세요.')
        if not external and not password:
            return _back(request, error='처음 배치하는 외부 강사는 비밀번호도 정해 주세요.')
        if password:
            changed = bool(external) and not check_password(password, external.password)
            external = external or InquiryExternalTeacher(name=name)
            external.password = make_password(password)
            external.fail_count, external.locked_until = 0, None
    if not accounts and not external:
        return _back(request, error='배치할 강사를 골라 주세요.')
    with transaction.atomic():
        if external:
            external.save()
            external.courses.add(*courses)
        for course in courses:
            course.instructors.add(*accounts)
    note = f' {name} 강사의 비밀번호는 새 것으로 바뀌었어요.' if changed else ''
    return _back(request, notice=f'{len(courses)}개 반에 강사를 배치했어요.{note}')


@_staff_only
def course_unassign(request, pk):
    course = get_object_or_404(InquiryCourse, pk=pk)
    account = request.POST.get('account', '')
    external = request.POST.get('external', '')
    if account.isdigit():
        course.instructors.remove(int(account))
    elif external.isdigit():
        course.external_teachers.remove(int(external))
        _drop_unused_teachers()
    return _back(request, notice=f'{course.label} 강사 배치를 뺐어요.')


def _managed_course(request, pk):
    course = get_object_or_404(InquiryCourse, pk=pk)
    return course if can_manage(request, course) else None


def course_page(request, pk):
    course = _managed_course(request, pk)
    if not course:
        return redirect('inquiry_teacher')
    return render(request, 'arcade/inquiry_teacher_course.html', {
        'course': course, 'entry_url': request.build_absolute_uri(reverse('subject_inquiry')),
    })


def course_status(request, pk):
    """강사 화면이 10초마다 부르는 목록. 작성 내용(data)은 읽지 않는다."""
    course = _managed_course(request, pk)
    if not course:
        return JsonResponse({'ok': False}, status=403)
    since = timezone.now() - ONLINE_WINDOW
    students = course.students.defer('data').annotate(
        slides=Count('images', filter=Q(images__kind='slide'))).order_by('number')
    return JsonResponse({'ok': True, 'students': [{
        'id': s.pk, 'number': s.number, 'name': s.name,
        'online': bool(s.last_seen and s.last_seen >= since),
        'step': s.step, 'sheet': s.sheet_filled, 'report': s.report_filled, 'slides': s.slides,
    } for s in students]})


SHEET_SECTIONS = [
    ('1. 나의 관심 교과 찾기', [('선택한 이유', 'tpReason'), ('궁금했던 점', 'tpCuriosity')]),
    ('2. AI활용 질문 만들기', [('내가 선택한 질문', 'tpQuestion')]),
    ('3. AI활용 답변받기', [('AI에게 입력한 질문', 'tpStep1Question'),
                          ('가장 흥미로웠던 점', 'tpInterest1'), ('왜 흥미로웠나요?', 'tpInterestWhy'),
                          ('AI의 설명이 이해가 잘 되었나요?', 'tpInterestUnder')]),
    ('4. CRAFT 활용 질문구체화', [('맥락', 'craftContext'), ('역할', 'craftRole'), ('명령', 'craftAction'),
                          ('형식', 'craftFormat'), ('어조', 'craftTone'), ('내가 선택한 질문', 'tpQuestion2')]),
    ('5. 탐구질문에 대한 답변 구체화', [('업그레이드 - 맥락', 'upContext'),
                          ('업그레이드 - 역할', 'upRole'), ('업그레이드 - 명령', 'upAction'),
                          ('업그레이드 - 형식', 'upFormat'), ('업그레이드 - 어조', 'upTone'),
                          ('내가 수정한 질문', 'tpMyTopic')]),
    ('6. 구체화 답변 체크하기', [('가장 흥미로웠던 점', 'tpFinalInterest1'), ('왜 흥미로웠나요?', 'tpFinalInterestWhy'),
                                  ('AI의 설명이 이해가 잘 되었나요?', 'tpFinalInterestUnder'),
                                  ('새로 생긴 궁금증', 'tpFinalMore'),
                                  ('수업 내용과 같은 점·다른 점', 'tpFinalCompare'),
                                  ('사실인지 확인할 곳', 'tpFinalTrust')]),
    ('7. 나의 프롬프트 돌아보기', [('새롭게 생각하게 된 것', 'reflect1'), ('처음·마지막 질문의 차이', 'reflect2'),
                            ('다음에 더 구체적으로 입력할 것', 'reflect3'),
                            ('두 답변(3번·6번)의 차이점', 'reflect4'), ('더 도움이 된 답변과 이유', 'reflect5')]),
]
# 보고서의 선택 항목. 화면(_inquiry_report_js.html)의 목록과 같아야 한다.
RP_METHODS = ['교과서 및 책 조사', '인터넷 자료 조사', '생성형 AI 활용', '관찰', '실험', '설문조사',
              '자료·데이터 분석', '사례 비교', '기타']
RP_VERIFY = ['누가 만든 자료인지 확인했다.', '자료가 언제 만들어졌는지 확인했다.', '다른 자료와 내용을 비교했다.',
             'AI가 알려준 정보도 다른 자료에서 확인했다.', '실제로 존재하는 출처인지 확인했다.']


# 학생이 '내가 선택한 질문'을 스스로 점검하는 항목. 화면(_inquiry_report_js.html)의 TP_Q_CHECKS 와 같아야 한다.
QUESTION_CHECKS = ['내가 궁금한 질문이에요.', '수업에서 배운 내용과 관련 있어요.',
                   '`왜?`나 `어떻게?`로 묻는 질문이에요.', '찾아보거나 관찰해서 답을 알아볼 수 있어요.',
                   '너무 크지 않아서 내가 직접 해 볼 수 있어요.']


# 보고서의 '생성형 AI 활용 과정' 칸. 화면(_inquiry_report_js.html)의 RP_AI_FIELDS 와 같아야 한다.
RP_AI_FIELDS = [('rpAiFirst', '처음 AI에게 한 질문'),
                ('rpAiCraft', '맥락·역할·명령·형식·어조로 구체화한 질문'),
                ('rpAiCompare', '두 질문의 답변은 어떻게 달랐나요?'),
                ('rpAiHelp', '어느 답변이 더 도움이 되었나요? 그 이유는?'),
                ('rpAiCheck', 'AI 답변 중 직접 확인하거나 고친 내용')]


def _text(value):
    return value.strip() if isinstance(value, str) else ''


def _question_checks(data, check_id='tpQCheck'):
    checks = {c for c in data.get('checks') or [] if isinstance(c, str)}
    return [(f'{check_id}|{label}' in checks, label) for label in QUESTION_CHECKS]


def _sections(layout, data):
    fields = data.get('fields') or {}
    return [(title, [(label, _text(fields.get(key))) for label, key in rows]) for title, rows in layout]


def _report_sheet(data):
    """학생이 인쇄(PDF 저장)할 때 보는 보고서 양식에 넣을 값."""
    fields = {key: _text(value) for key, value in (data.get('fields') or {}).items()}
    checks = {c for c in data.get('checks') or [] if isinstance(c, str)}
    return {
        'f': fields,
        'methods': [(f'rpMethods|{m}' in checks, m) for m in RP_METHODS],
        'verify': [(f'rpVerify|{v}' in checks, v) for v in RP_VERIFY],
        'sources': [(mark, fields.get(f'rpLearn{i}', ''), fields.get(f'rpFrom{i}', ''))
                    for i, mark in enumerate('①②③', 1)],
        'ai': [(label, fields.get(key, '')) for key, label in RP_AI_FIELDS],
    }


def student_page(request, pk):
    student = get_object_or_404(InquiryStudent.objects.select_related('course'), pk=pk)
    if not can_manage(request, student.course):
        return redirect('inquiry_teacher')
    data = student.data if isinstance(student.data, dict) else {}
    summary = data.get('summary') if isinstance(data.get('summary'), dict) else {}
    images = [(img.kind, img.slot, _image_info(img)['url']) for img in student.images.all()]
    return render(request, 'arcade/inquiry_teacher_student.html', {
        'course': student.course, 'student': student,
        'subject': _text(summary.get('subject')), 'unit': _text(summary.get('unit')),
        'sheet': _sections(SHEET_SECTIONS, data), 'report': _report_sheet(data),
        'qchecks': _question_checks(data), 'qchecks2': _question_checks(data, 'tpQCheck2'),
        'slides': [(slot, url) for kind, slot, url in images if kind == 'slide'],
        'results': [(slot, url) for kind, slot, url in images if kind == 'result'],
    })


def _managed_student(request, pk):
    student = get_object_or_404(InquiryStudent.objects.select_related('course'), pk=pk)
    return student if can_manage(request, student.course) else None


@require_POST
def student_reset_pin(request, pk):
    student = _managed_student(request, pk)
    if not student:
        return HttpResponseForbidden('권한이 없어요.')
    student.pin_hash, student.pin_fail_count, student.locked_until = '', 0, None
    student.save(update_fields=['pin_hash', 'pin_fail_count', 'locked_until'])
    return redirect(reverse('inquiry_student_page', args=[pk]) + '?reset=1')


@require_POST
def student_update(request, pk):
    """강사가 학생의 번호·이름을 고친다. 작성 내용은 그대로 둔다."""
    student = _managed_student(request, pk)
    if not student:
        return HttpResponseForbidden('권한이 없어요.')
    name = ' '.join(request.POST.get('name', '').split())
    try:
        number = int(request.POST.get('number', ''))
    except ValueError:
        number = 0
    if not 1 <= number <= 60 or not 1 <= len(name) <= 20:
        return JsonResponse({'ok': False, 'error': '번호(1~60)와 이름(20자 이내)을 확인해 주세요.'}, status=400)
    student.number, student.name = number, name
    try:
        with transaction.atomic():
            student.save(update_fields=['number', 'name'])
    except IntegrityError:
        return JsonResponse({'ok': False, 'error': '같은 번호의 학생이 이미 있어요.'}, status=400)
    return JsonResponse({'ok': True})


@require_POST
def student_delete(request, pk):
    student = _managed_student(request, pk)
    if not student:
        return HttpResponseForbidden('권한이 없어요.')
    course_id = student.course_id
    student.delete()
    if request.headers.get('x-requested-with') == 'fetch':
        return JsonResponse({'ok': True})
    return redirect('inquiry_course', course_id)


@require_POST
def students_clear(request, pk):
    """반은 두고 학생 자료만 모두 지운다."""
    course = _managed_course(request, pk)
    if not course:
        return HttpResponseForbidden('권한이 없어요.')
    course.students.all().delete()
    return redirect('inquiry_course', pk)

"""특강 입장 코드 : 회원가입 없이 '코드 + 이름'으로 정해진 시간에 정해진 과정만 학습한다.

- 학생은 /lecture/ 에서 코드, 학년반번호, 이름을 적고 입장한다. 학생마다 비밀번호가 없는 임시 계정이 만들어지고,
  같은 코드에 같은 학년반번호와 이름으로 다시 들어오면 같은 계정(학습 기록)을 이어 쓴다.
- LectureGuestMiddleware 가 임시 계정이 갈 수 있는 화면을 코드의 과정으로 제한하고,
  이용 시간이 끝나거나 코드가 꺼지면 로그아웃시킨다.
"""
import csv
import re
import secrets
from datetime import timedelta
import unicodedata

from django import forms
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from urllib.parse import quote

from arcade.models import UserProfile

from .models import Chapter, Item, LearningProgram, LectureCode, LectureGuest, MockExamResult, UserProgress

SESSION_KEY = "lecture_guest"
FAIL_LIMIT = 100          # 같은 인터넷(IP)에서 10분 동안 틀릴 수 있는 횟수. 학교는 IP를 함께 쓴다.
FAIL_WINDOW = 600
# 학년(1자리) + 반(1자리) + 번호(2자리). 예: 2학년 1반 1번 → 2101
STUDENT_NO = re.compile(r"[1-6][1-9](?!00)[0-9]{2}")


def normalize(text):
    """'이리공업고 1조'와 '이리공업고1조'를 같게 본다."""
    return "".join(unicodedata.normalize("NFC", text or "").split()).lower()


# ---------------------------------------------------------------- 접근 제한
ITEM_URLS = {"item_page", "mission_save", "robot_quiz", "robot_mission", "robot_asset"}
PROGRAM_URLS = {"course_home", "course_curriculum_preview"}


def _is_allowed(request, url_name, kwargs, program_id):
    if url_name in PROGRAM_URLS:
        return kwargs.get("program_id") == program_id
    if url_name == "chapter_detail":
        return Chapter.objects.filter(id=kwargs.get("chapter_id"), program_id=program_id).exists()
    if url_name in ITEM_URLS:
        return Item.objects.filter(id=kwargs.get("item_id"), chapter__program_id=program_id).exists()
    if url_name in ("grade_code", "mock_submit"):
        item_id = request.POST.get("item_id", "")
        return item_id.isdigit() and Item.objects.filter(id=item_id, chapter__program_id=program_id).exists()
    return False


class LectureGuestMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        # 일반 회원은 세션 표시가 없으므로 DB를 보지 않는다
        if not request.session.get(SESSION_KEY) or not request.user.is_authenticated:
            return None
        guest = (LectureGuest.objects.select_related("lecture__program")
                 .filter(user=request.user).first())
        if guest is None:
            return None
        if request.path.startswith(("/static/", "/media/")):
            return None
        url_name = request.resolver_match.url_name if request.resolver_match else None
        if url_name in ("logout", "lecture_enter"):
            request.lecture_guest = guest
            return None
        if not guest.lecture.is_open():
            logout(request)
            if request.method != "GET":
                return JsonResponse({"error": "특강 이용 시간이 끝났어요."}, status=403)
            messages.warning(request, "특강 이용 시간이 끝났어요.")
            return redirect("lecture_enter")
        request.lecture_guest = guest
        if _is_allowed(request, url_name, view_kwargs, guest.lecture.program_id):
            return None
        if request.method != "GET":
            return JsonResponse({"error": "특강에서는 사용할 수 없는 기능이에요."}, status=403)
        return redirect("course_home", program_id=guest.lecture.program_id)


# ---------------------------------------------------------------- 학생 입장
def _client_ip(request):
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR", "")


def _enter_guest(lecture, name):
    """코드와 이름에 해당하는 임시 계정을 찾거나 만든다. 정원이 차면 None."""
    name_key = normalize(name)
    with transaction.atomic():
        lecture = LectureCode.objects.select_for_update().get(pk=lecture.pk)
        guest = LectureGuest.objects.select_related("user").filter(lecture=lecture, name_key=name_key).first()
        if guest:
            guest.last_entered_at = timezone.now()
            guest.save(update_fields=["last_entered_at"])
            return guest
        if lecture.guests.count() >= lecture.max_guests:
            return None
        safe = "".join(ch for ch in name_key if ch.isalnum())[:20] or "학생"
        user = User(username=f"특강{lecture.pk}_{safe}_{secrets.token_hex(3)}", first_name=name[:30])
        user.set_unusable_password()
        user._skip_profile = True
        user.save()
        UserProfile.objects.create(user=user, user_type="general", real_name=name,
                                   is_approved=False, onboarding_complete=True)
        return LectureGuest.objects.create(lecture=lecture, user=user, name=name, name_key=name_key,
                                           last_entered_at=timezone.now())


@never_cache
def enter(request):
    error = ""
    code_text = (request.POST.get("code") or request.GET.get("code") or "").strip()
    student_no = "".join((request.POST.get("student_no") or "").split())
    name = " ".join((request.POST.get("name") or "").split())
    if request.method == "POST":
        fail_key = f"lecture-fail:{_client_ip(request)}"
        lecture = LectureCode.objects.filter(code_key=normalize(code_text)).first() if code_text else None
        if cache.get(fail_key, 0) >= FAIL_LIMIT:
            error = "잘못 입력한 횟수가 너무 많아요. 10분 뒤에 다시 해 주세요."
        elif lecture is None or not lecture.is_active:
            cache.add(fail_key, 0, FAIL_WINDOW)
            cache.incr(fail_key)
            error = "입장 코드가 맞지 않아요. 선생님이 알려준 코드를 확인해 주세요."
        elif timezone.now() < lecture.start_at:
            start = timezone.localtime(lecture.start_at)
            error = f"아직 시작 전이에요. {start:%m월 %d일 %H:%M}부터 들어올 수 있어요."
        elif not lecture.is_open():
            error = "이용 시간이 끝난 코드예요."
        elif not STUDENT_NO.fullmatch(student_no):
            error = "학년반번호를 숫자 4자리로 적어 주세요. (예: 2학년 1반 1번 → 2101)"
        elif not 2 <= len(name) <= 20:
            error = "이름을 2~20자로 적어 주세요."
        else:
            guest = _enter_guest(lecture, f"{student_no} {name}")
            if guest is None:
                error = "이 코드의 정원이 가득 찼어요. 선생님께 알려 주세요."
            else:
                login(request, guest.user, backend="django.contrib.auth.backends.ModelBackend")
                request.session[SESSION_KEY] = True
                return redirect("course_home", program_id=lecture.program_id)
    return render(request, "learning_program/lecture_enter.html",
                  {"error": error, "code": code_text, "student_no": student_no, "name": name})


# ---------------------------------------------------------------- 관리자
def _staff(user):
    return user.is_staff or user.is_superuser


TEACHER_TYPES = ("teacher", "medulab_teacher")   # 강사회원, 메듀랩 강사


def is_teacher(user):
    """승인된 강사회원·메듀랩 강사인가"""
    profile = getattr(user, "profile", None)
    return bool(user.is_authenticated and profile and profile.user_type in TEACHER_TYPES and profile.is_approved)


def teacher_candidates():
    return (User.objects.filter(profile__user_type__in=TEACHER_TYPES, profile__is_approved=True, is_active=True)
            .select_related("profile").order_by("profile__real_name", "username"))


def can_view(user, lecture):
    """관리자는 모든 코드, 강사는 자신에게 배치된 코드만 볼 수 있다."""
    if not user.is_authenticated:
        return False
    if _staff(user):
        return True
    return is_teacher(user) and lecture.teachers.filter(pk=user.pk).exists()


class WindowForm(forms.Form):
    start_at = forms.DateTimeField(label="시작 일시", widget=forms.DateTimeInput(
        attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"))
    end_at = forms.DateTimeField(label="종료 일시", widget=forms.DateTimeInput(
        attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"))

    def clean(self):
        data = super().clean()
        if data.get("start_at") and data.get("end_at") and data["end_at"] <= data["start_at"]:
            raise forms.ValidationError("종료 일시는 시작 일시보다 뒤여야 해요.")
        return data


class TeacherChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, user):
        return _teacher_label(user)


def _teacher_field():
    return TeacherChoiceField(label="담당 강사 (강사회원·메듀랩 강사)", required=False,
                              queryset=User.objects.none(), widget=forms.CheckboxSelectMultiple)


class CreateForm(WindowForm):
    program = forms.ModelChoiceField(label="열어 줄 과정", queryset=LearningProgram.objects.order_by("name"))
    name = forms.CharField(label="코드 이름", max_length=40,
                           widget=forms.TextInput(attrs={"placeholder": "예: 메듀랩"}))
    count = forms.IntegerField(label="코드 개수", min_value=1, max_value=30, initial=1,
                               help_text="2개 이상이면 '메듀랩 1조, 2조 …'처럼 만들어요.")
    unit = forms.ChoiceField(label="단위", choices=[("조", "조"), ("반", "반"), ("random", "임의 숫자 4자리")],
                             help_text="'임의 숫자 4자리'는 '메듀랩 3817'처럼 번호를 맞히기 어렵게 만들어요.")
    max_guests = forms.IntegerField(label="코드당 최대 인원", min_value=1, max_value=500, initial=25)
    duration = forms.FloatField(label="사용 시간 (시간)", min_value=0.1, initial=1, required=False,
                                widget=forms.NumberInput(attrs={"step": "any", "min": "0.1", "list": "lcDurations"}),
                                help_text="시작 일시를 고르면 종료 일시가 자동으로 정해져요. (1.5 = 1시간 30분)")
    end_at = forms.DateTimeField(label="종료 일시", required=False, widget=forms.DateTimeInput(
        attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"))
    teachers = _teacher_field()

    field_order = ["program", "name", "count", "unit", "max_guests", "duration", "start_at", "end_at", "teachers"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["teachers"].queryset = teacher_candidates()

    def clean(self):
        # 종료 일시를 비워 두면(자바스크립트를 못 쓸 때) 시작 일시 + 사용 시간으로 정한다
        data = self.cleaned_data
        if data.get("start_at") and not data.get("end_at") and not self.errors.get("end_at"):
            if data.get("duration"):
                try:
                    data["end_at"] = data["start_at"] + timedelta(minutes=round(data["duration"] * 60))
                except (OverflowError, ValueError):     # 달력이 표현할 수 없을 만큼 긴 시간
                    self.add_error("duration", "사용 시간이 너무 길어요.")
            else:
                self.add_error("end_at", "종료 일시나 사용 시간을 적어 주세요.")
        return super().clean()

    def codes(self):
        d = self.cleaned_data
        base = " ".join(d["name"].split())
        if d["unit"] == "random":                       # '메듀랩 3817' 처럼 서로 다른 임의 번호
            numbers = set()
            while len(numbers) < d["count"]:
                numbers.add(secrets.randbelow(9000) + 1000)
            return [f"{base} {n}" for n in sorted(numbers)]
        return [base] if d["count"] == 1 else [f"{base} {i}{d['unit']}" for i in range(1, d["count"] + 1)]


class EditForm(WindowForm):
    code = forms.CharField(label="코드", max_length=60,
                           help_text="코드를 바꾸면 학생은 새 코드로 입장해야 해요. (이미 입장한 학생 기록은 그대로예요)")
    program = forms.ModelChoiceField(label="열어 줄 과정", queryset=LearningProgram.objects.order_by("name"))
    max_guests = forms.IntegerField(label="최대 인원", min_value=1, max_value=500)
    is_active = forms.BooleanField(label="사용 (끄면 바로 차단)", required=False)
    teachers = _teacher_field()

    field_order = ["code", "program", "max_guests", "start_at", "end_at", "is_active", "teachers"]

    def __init__(self, *args, lecture_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.lecture_id = lecture_id
        self.fields["teachers"].queryset = teacher_candidates()

    def clean_code(self):
        code = " ".join(self.cleaned_data["code"].split())
        if not code:
            raise forms.ValidationError("코드를 적어 주세요.")
        if LectureCode.objects.filter(code_key=normalize(code)).exclude(pk=self.lecture_id).exists():
            raise forms.ValidationError("이미 있는 코드예요.")
        return code


def _teacher_label(user):
    p = getattr(user, "profile", None)
    return f"{p.display_name if p else user.username} ({user.username})"


@login_required
def code_list(request):
    if not _staff(request.user):
        return _my_codes(request)
    form = CreateForm()
    edit_form = EditForm(prefix="edit")
    window = WindowForm(prefix="bulk")
    open_modal, edit_id, checked_ids = "", None, []
    if request.method == "POST":
        action = request.POST.get("action") or ""
        if action == "create":
            form = CreateForm(request.POST)
            open_modal = "create"
            if form.is_valid():
                d = form.cleaned_data
                names = form.codes()
                taken = list(LectureCode.objects.filter(code_key__in=[normalize(n) for n in names])
                             .values_list("code", flat=True))
                if taken:
                    form.add_error("name", "이미 있는 코드예요: " + ", ".join(taken))
                else:
                    try:
                        with transaction.atomic():
                            for n in names:
                                lecture = LectureCode.objects.create(
                                    code=n, code_key=normalize(n), program=d["program"],
                                    start_at=d["start_at"], end_at=d["end_at"], max_guests=d["max_guests"])
                                lecture.teachers.set(d["teachers"])
                    except IntegrityError:
                        form.add_error("name", "같은 코드가 이미 있어요.")
                    else:
                        messages.success(request, f"입장 코드 {len(names)}개를 만들었어요.")
                        return redirect("lecture_code_list")
        elif action == "edit":
            lecture = LectureCode.objects.filter(pk=request.POST.get("id") or 0).first()
            if lecture is None:
                messages.warning(request, "수정할 코드를 찾을 수 없어요.")
                return redirect("lecture_code_list")
            edit_form = EditForm(request.POST, prefix="edit", lecture_id=lecture.pk)
            open_modal, edit_id = "edit", lecture.pk
            if edit_form.is_valid():
                d = edit_form.cleaned_data
                lecture.code, lecture.code_key = d["code"], normalize(d["code"])
                lecture.program, lecture.start_at, lecture.end_at = d["program"], d["start_at"], d["end_at"]
                lecture.max_guests, lecture.is_active = d["max_guests"], d["is_active"]
                lecture.save()
                lecture.teachers.set(d["teachers"])
                messages.success(request, f"'{lecture.code}' 코드를 수정했어요.")
                return redirect("lecture_code_list")
        elif action == "set_teachers":                       # 목록의 '담당 강사' 칸에서 바로 배정
            lecture = LectureCode.objects.filter(pk=request.POST.get("id") or 0).first()
            if lecture is None:
                messages.warning(request, "코드를 찾을 수 없어요.")
            else:
                picked = [i for i in request.POST.getlist("teachers") if i.isdigit()]
                lecture.teachers.set(teacher_candidates().filter(pk__in=picked))
                names = ", ".join(t.profile.display_name for t in lecture.teachers.select_related("profile"))
                messages.success(request, f"'{lecture.code}' 담당 강사: {names}" if names
                                 else f"'{lecture.code}' 담당 강사를 비웠어요.")
            return redirect("lecture_code_list")
        elif action.startswith(("toggle:", "delete:")):      # 코드 한 줄의 켜기/끄기, 삭제 버튼
            kind, _, pk = action.partition(":")
            lecture = (LectureCode.objects.filter(pk=pk).annotate(n=Count("guests")).first()
                       if pk.isdigit() else None)
            if lecture is None:
                messages.warning(request, "코드를 찾을 수 없어요.")
            elif kind == "toggle":
                lecture.is_active = not lecture.is_active
                lecture.save(update_fields=["is_active"])
                messages.success(request, f"'{lecture.code}' 코드를 {'켰어요' if lecture.is_active else '껐어요'}.")
            elif lecture.n and lecture.is_open():
                messages.warning(request, f"'{lecture.code}'은(는) 지금 이용 중이라 지울 수 없어요. 먼저 끄기를 누른 뒤 지워 주세요.")
            else:
                with transaction.atomic():
                    # 입장한 학생의 임시 계정과 그 학습·점수 기록도 함께 지운다 (회원 계정은 건드리지 않는다)
                    User.objects.filter(lecture_guest__lecture=lecture).delete()
                    lecture.delete()
                messages.success(request, f"'{lecture.code}' 코드를 지웠어요." + (
                    f" 입장했던 학생 {lecture.n}명의 기록도 함께 지웠어요." if lecture.n else ""))
            return redirect("lecture_code_list")
        else:
            ids = [i for i in request.POST.getlist("ids") if i.isdigit()]
            selected = LectureCode.objects.filter(id__in=ids)
            if not ids:
                messages.warning(request, "먼저 코드를 선택해 주세요.")
                return redirect("lecture_code_list")
            if action == "window":
                window = WindowForm(request.POST, prefix="bulk")
                checked_ids = ids          # 오류가 있으면 체크와 '한꺼번에 바꾸기' 메뉴를 그대로 보여 준다
                if window.is_valid():
                    n = selected.update(**window.cleaned_data)
                    messages.success(request, f"{n}개 코드의 이용 시간을 바꿨어요.")
                    return redirect("lecture_code_list")
            elif action in ("on", "off"):
                n = selected.update(is_active=action == "on")
                messages.success(request, f"{n}개 코드를 {'켰어요' if action == 'on' else '껐어요'}.")
                return redirect("lecture_code_list")
            elif action in ("add_teacher", "remove_teacher"):
                teacher = teacher_candidates().filter(pk=request.POST.get("teacher") or 0).first()
                if teacher is None:
                    messages.warning(request, "배치할 강사를 선택해 주세요.")
                else:
                    for lecture in selected:
                        (lecture.teachers.add if action == "add_teacher" else lecture.teachers.remove)(teacher)
                    messages.success(request, f"{teacher.profile.display_name} 강사를 {selected.count()}개 코드에서 "
                                              f"{'배치했어요' if action == 'add_teacher' else '해제했어요'}.")
                return redirect("lecture_code_list")
            elif action == "delete":
                unused = selected.annotate(n=Count("guests")).filter(n=0).values_list("id", flat=True)
                n = LectureCode.objects.filter(id__in=list(unused)).delete()[0]
                skipped = len(ids) - n
                messages.success(request, f"{n}개를 지웠어요." + (
                    f" 입장한 학생이 있는 {skipped}개는 남겨 두었어요(한 줄의 삭제 버튼으로 지울 수 있어요)." if skipped else ""))
                return redirect("lecture_code_list")
    codes = list(LectureCode.objects.select_related("program").prefetch_related("teachers__profile")
                 .annotate(guest_count=Count("guests")).order_by("-start_at", "id"))
    for c in codes:
        c.start_input = timezone.localtime(c.start_at).strftime("%Y-%m-%dT%H:%M")
        c.end_input = timezone.localtime(c.end_at).strftime("%Y-%m-%dT%H:%M")
        c.teacher_ids = ",".join(str(t.pk) for t in c.teachers.all())
    return render(request, "learning_program/lecture_codes.html", {
        "form": form, "edit_form": edit_form, "window": window, "codes": codes,
        "open_modal": open_modal, "edit_id": edit_id, "checked_ids": checked_ids,
        "entry_url": request.build_absolute_uri("/lecture/"),
        "teachers": [(t.pk, _teacher_label(t)) for t in teacher_candidates()],
    })


def _my_codes(request):
    """강사: 자신에게 배치된 코드 목록 (보기만 가능)"""
    if not is_teacher(request.user):
        messages.warning(request, "관리자와 담당 강사만 볼 수 있어요.")
        return redirect("home")
    codes = (LectureCode.objects.filter(teachers=request.user).select_related("program")
             .annotate(guest_count=Count("guests")).order_by("-start_at", "id"))
    return render(request, "learning_program/lecture_my_codes.html", {"codes": codes})


def _mock_columns(lecture):
    """점수표에 보여 줄 모의고사 항목 (이 과정의 '모의고사' 단원, 특강 학생에게 열린 것만)"""
    items = (Item.objects.filter(chapter__program=lecture.program, chapter__title__contains="모의고사",
                                 explain_html__contains='data-qid=')          # 채점할 문항이 있는 항목만
             .filter(Q(is_hidden=False) & (Q(audience="") | Q(audience__contains=",lecture_guest,")))
             .order_by("chapter__number", "number", "id"))
    columns = []
    for it in items:
        m = re.match(r"\s*모의고사\s*(\d+)\s*회", it.title)
        it.short = f"{m.group(1)}회" if m else it.title[:8]
        columns.append(it)
    return columns


def _score_rows(lecture):
    """학생별로 [모의고사 칸마다 (최근 점수, 제출 횟수, 최고점)] 를 붙여 돌려준다."""
    columns = _mock_columns(lecture)
    guests = list(lecture.guests.select_related("user"))
    guests.sort(key=lambda g: (g.student_no or "9999", g.student_name))
    results = {}
    for r in MockExamResult.objects.filter(user__lecture_guest__lecture=lecture,
                                           item__in=columns).order_by("created_at", "id"):
        results.setdefault((r.user_id, r.item_id), []).append(r)
    def open_q(prefix=""):
        return (Q(**{prefix + "is_hidden": False})
                & (Q(**{prefix + "audience": ""}) | Q(**{prefix + "audience__contains": ",lecture_guest,"})))
    total = Item.objects.filter(open_q(), chapter__program=lecture.program).count()
    done = dict(UserProgress.objects.filter(
        open_q("item__"), completed=True, user__lecture_guest__lecture=lecture,
        item__chapter__program=lecture.program,
    ).values_list("user_id").annotate(n=Count("id")))
    for g in guests:
        g.done = done.get(g.user_id, 0)
        g.cells = []
        for col in columns:
            rs = results.get((g.user_id, col.id), [])
            g.cells.append({"latest": rs[-1].score if rs else None, "tries": len(rs),
                            "best": max(r.score for r in rs) if rs else None,
                            "correct": rs[-1].correct if rs else None, "total": rs[-1].total if rs else None})
    return columns, guests, total


SCHEDULE_MAX_BYTES = 8 * 1024 * 1024


def _schedule_action(request, lecture):
    """일정 안내 이미지 올리기·지우기 (관리자만)"""
    back = redirect(reverse("lecture_code_detail", args=[lecture.pk]) + "#sched")
    if not _staff(request.user):
        messages.warning(request, "관리자만 일정 이미지를 바꿀 수 있어요.")
        return back
    if request.POST.get("action") == "schedule_remove":
        if lecture.schedule_image:
            lecture.schedule_image.delete(save=False)
            lecture.schedule_image = ""
            lecture.save(update_fields=["schedule_image"])
        messages.success(request, "일정 안내 이미지를 지웠어요.")
        return back
    upload = request.FILES.get("schedule_image")
    if upload is None:
        messages.error(request, "이미지 파일을 골라 주세요.")
        return back
    if upload.size > SCHEDULE_MAX_BYTES:
        messages.error(request, "이미지는 8MB 이하로 올려 주세요.")
        return back
    try:
        from PIL import Image
        with Image.open(upload) as im:
            im.verify()
            fmt = (im.format or "").upper()
        upload.seek(0)
    except Exception:
        messages.error(request, "이미지 파일이 아니에요. PNG·JPG·WEBP 파일을 올려 주세요.")
        return back
    if fmt not in ("PNG", "JPEG", "WEBP"):
        messages.error(request, "PNG·JPG·WEBP 파일만 올릴 수 있어요.")
        return back
    if lecture.schedule_image:
        lecture.schedule_image.delete(save=False)
    ext = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[fmt]
    lecture.schedule_image.save(f"lecture{lecture.pk}_{secrets.token_hex(4)}.{ext}", upload, save=True)
    messages.success(request, "일정 안내 이미지를 올렸어요.")
    return back


def _guest_action(request, lecture):
    """잘못 입장한 학생의 학년반번호·이름을 고치거나, 학생과 그 기록을 지운다 (관리자·담당 강사)"""
    back = redirect("lecture_code_detail", pk=lecture.pk)
    guest = LectureGuest.objects.select_related("user").filter(pk=request.POST.get("guest_id") or 0,
                                                                 lecture=lecture).first()
    if guest is None:
        messages.warning(request, "학생을 찾을 수 없어요. 새로고침한 뒤 다시 해 주세요.")
        return back
    action = request.POST.get("action")
    if action == "delete_guest":
        user = guest.user
        if user.is_staff or user.is_superuser or user.has_usable_password():
            messages.error(request, "특강 임시 계정이 아니라 지울 수 없어요.")
            return back
        label = guest.name
        user.delete()     # 입장 기록·모의고사 점수·학습 기록이 함께 지워진다
        messages.success(request, f"'{label}' 학생과 그 기록을 지웠어요.")
    elif action == "edit_guest":
        student_no = "".join((request.POST.get("student_no") or "").split())
        name = " ".join((request.POST.get("name") or "").split())
        if not STUDENT_NO.fullmatch(student_no):
            messages.error(request, "학년반번호를 숫자 4자리로 적어 주세요. (예: 2학년 1반 1번 → 2101)")
        elif not 2 <= len(name) <= 20:
            messages.error(request, "이름을 2~20자로 적어 주세요.")
        else:
            full = f"{student_no} {name}"
            key = normalize(full)
            if LectureGuest.objects.filter(lecture=lecture, name_key=key).exclude(pk=guest.pk).exists():
                messages.error(request, f"'{full}' 학생이 이미 있어요. 같은 학생이면 잘못 만든 쪽을 지워 주세요.")
            else:
                old = guest.name
                guest.name, guest.name_key = full, key
                guest.save(update_fields=["name", "name_key"])
                guest.user.first_name = full[:30]
                guest.user.save(update_fields=["first_name"])
                UserProfile.objects.filter(user=guest.user).update(real_name=full)
                messages.success(request, f"'{old}' → '{full}'(으)로 고쳤어요. 이제 이 이름으로 들어오면 같은 기록이 이어져요.")
    return back


@login_required
def code_detail(request, pk):
    lecture = get_object_or_404(LectureCode.objects.select_related("program"), pk=pk)
    if not can_view(request.user, lecture):
        messages.warning(request, "관리자와 담당 강사만 볼 수 있어요.")
        return redirect("home")
    if request.method == "POST":
        if request.POST.get("action") in ("schedule_upload", "schedule_remove"):
            return _schedule_action(request, lecture)
        return _guest_action(request, lecture)
    columns, guests, total = _score_rows(lecture)
    submitted = sum(1 for g in guests if any(c["latest"] is not None for c in g.cells))
    averages = []
    for i in range(len(columns)):
        scores = [g.cells[i]["latest"] for g in guests if g.cells[i]["latest"] is not None]
        averages.append({"n": len(scores), "avg": round(sum(scores) / len(scores), 1) if scores else None})
    return render(request, "learning_program/lecture_code_detail.html",
                  {"lecture": lecture, "guests": guests, "total": total, "columns": columns,
                   "submitted": submitted, "averages": averages,
                   "teacher_names": [t.profile.display_name for t in lecture.teachers.select_related("profile")],
                   "is_staff_view": _staff(request.user)})


@login_required
def mock_analysis_view(request, pk, item_id):
    """모의고사 한 회차를 문항별로 분석한 화면 (관리자 또는 담당 강사)"""
    from . import mock_analysis
    lecture = get_object_or_404(LectureCode.objects.select_related("program"), pk=pk)
    if not can_view(request.user, lecture):
        messages.warning(request, "관리자와 담당 강사만 볼 수 있어요.")
        return redirect("home")
    columns = _mock_columns(lecture)
    item = next((c for c in columns if c.id == item_id), None)
    if item is None:
        raise Http404("이 코드에서 볼 수 있는 모의고사가 아니에요.")
    return render(request, "learning_program/lecture_mock_analysis.html", {
        "lecture": lecture, "item": item, "columns": columns,
        "data": mock_analysis.analyze(lecture, item)})


@login_required
def code_scores_csv(request, pk):
    """엑셀에서 열 수 있는 점수표 (코드 하나)"""
    lecture = get_object_or_404(LectureCode.objects.select_related("program"), pk=pk)
    if not can_view(request.user, lecture):
        return redirect("home")
    columns, guests, total = _score_rows(lecture)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(f"{lecture.code}_점수.csv")
    response.write("\ufeff")
    w = csv.writer(response)
    w.writerow(["코드", "학년반번호", "이름", "마지막 입장", "완료한 학습"]
               + [f"{c.short} 점수" for c in columns] + [f"{c.short} 맞힌 문항" for c in columns])
    for g in guests:
        w.writerow([lecture.code, g.student_no, g.student_name,
                    timezone.localtime(g.last_entered_at).strftime("%Y-%m-%d %H:%M") if g.last_entered_at else "",
                    f"{g.done}/{total}"]
                   + ["" if c["latest"] is None else c["latest"] for c in g.cells]
                   + ["" if c["correct"] is None else f"{c['correct']}/{c['total']}" for c in g.cells])
    return response

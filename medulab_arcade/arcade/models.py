import datetime
import os
import secrets
import shutil
import uuid
import zipfile
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone
from django.utils.text import slugify


SIGNUP_SOURCE_CHOICES = [
    '지인 소개', '네이버 검색', '인스타그램', '블로그', '유튜브', '카카오톡', '현수막/전단지', '학원 방문',
]


class UserProfile(models.Model):
    USER_TYPE_CHOICES = [
        ('student', '학생회원'),
        ('parent', '학부모회원'),
        ('general', '일반회원'),
        ('teacher', '강사회원'),
        ('medulab_member', '메듀랩 학생'),
        ('medulab_parent', '메듀랩 학부모'),
        ('medulab_staff', '메듀랩스텝'),
        ('medulab_inactive', '메듀랩 미수강생'),  # 더 이상 수강하지 않는 메듀랩 학생 (관리자 지정 전용)
        ('medulab_teacher', '메듀랩 강사'),  # 레거시: 신규 가입 화면에는 노출하지 않음
    ]

    # 공개 회원가입/소셜가입/온보딩 화면에 노출할 유형 (관리자 전용 유형 제외)
    PUBLIC_TYPE_CHOICES = [
        c for c in USER_TYPE_CHOICES if c[0] not in ('medulab_teacher', 'medulab_inactive')
    ]

    AUTO_APPROVE_TYPES = ('student', 'parent', 'general', 'teacher')
    FULL_ACCESS_TYPES = ('medulab_member', 'medulab_parent', 'medulab_teacher', 'medulab_staff', 'teacher')

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    real_name = models.CharField('이름', max_length=20, blank=True)
    birth_date = models.DateField('생년월일', null=True, blank=True)
    phone_number = models.CharField('전화번호', max_length=20, blank=True)
    nickname = models.CharField(
        '닉네임',
        max_length=30,
        blank=True,
        help_text='표시할 이름입니다. 비워 두면 이름, 그다음 아이디를 사용합니다.',
    )
    user_type = models.CharField(
        '회원 유형',
        max_length=20,
        choices=USER_TYPE_CHOICES,
        default='general',
    )
    is_approved = models.BooleanField('승인 여부', default=False)
    approved_at = models.DateTimeField('승인일시', null=True, blank=True)
    created_at = models.DateTimeField('가입일', auto_now_add=True)

    # 메듀랩 학부모 전용 추가 정보
    address = models.CharField('주소', max_length=255, blank=True)
    children_info = models.JSONField('자녀 정보 (JSON)', blank=True, null=True)

    # 메듀랩 학부모 알림 수신 설정 (실제 발송 기능은 추후 구현 예정, 우선 동의값만 저장)
    notify_attendance = models.BooleanField('출석 알림 수신', default=True)
    notify_news = models.BooleanField('소식 알림 수신', default=True)

    # 가입 경로(선택지 또는 직접 입력한 글)와 가입 사유
    signup_source = models.CharField('가입 경로', max_length=100, blank=True)
    signup_reason = models.TextField('가입 사유', blank=True)

    # 소셜 로그인 최초 가입 시 이름/생년월일/회원유형 등을 아직 입력받지 않은 상태
    onboarding_complete = models.BooleanField('추가정보 입력 완료', default=True)

    class Meta:
        verbose_name = '사용자 프로필'
        verbose_name_plural = '사용자 프로필'

    def __str__(self):
        return f'{self.user.username} ({self.get_user_type_display()})'

    @property
    def is_full_member(self):
        return self.user_type in self.FULL_ACCESS_TYPES and self.is_approved

    @property
    def can_learn(self):
        """교육 프로그램 학습(수강신청·문제 열람·답안 제출) 가능 여부: 관리자가 '수강신청 권한'에서 허용한 회원 유형
        (기본은 메듀랩 정회원과 강사회원). 승인이 필요한 유형은 승인이 끝나야 한다."""
        from courses.models import CourseAccessSetting   # 관리자가 정한 수강신청 가능 유형
        if self.user_type not in CourseAccessSetting.allowed_types():
            return False
        return self.is_approved or self.user_type not in self.FULL_ACCESS_TYPES

    @property
    def needs_approval(self):
        return self.user_type in self.FULL_ACCESS_TYPES and not self.is_approved

    # 메듀랩 회원 승인을 거절할 때 바꿔 주는 일반 가입 유형 (승인 없이 바로 가입 완료되는 유형)
    REJECT_FALLBACK_TYPES = {
        'medulab_member': 'student',
        'medulab_parent': 'parent',
        'medulab_teacher': 'teacher',
        'medulab_staff': 'general',
    }

    @property
    def reject_fallback_type(self):
        return self.REJECT_FALLBACK_TYPES.get(self.user_type, 'general')

    @property
    def reject_fallback_label(self):
        return dict(self.USER_TYPE_CHOICES)[self.reject_fallback_type]

    @property
    def display_name(self):
        return self.nickname or self.real_name or self.user.username


class Badge(models.Model):
    CATEGORY_TYPING = 'typing'
    CATEGORY_LEARNING = 'learning'
    CATEGORY_MILESTONE = 'milestone'
    CATEGORY_CHOICES = [
        (CATEGORY_TYPING, '타자연습'),
        (CATEGORY_LEARNING, '학습과정'),
        (CATEGORY_MILESTONE, '성장기록'),
    ]

    code = models.CharField('배지 코드', max_length=120, unique=True)
    name = models.CharField('배지명', max_length=100)
    description = models.TextField('설명', blank=True)
    icon = models.CharField('아이콘', max_length=10, default='🏅')
    color = models.CharField('포인트 색상', max_length=7, default='#f5c451')
    category = models.CharField('배지 분류', max_length=20, choices=CATEGORY_CHOICES, default=CATEGORY_MILESTONE)
    criteria_type = models.CharField('획득 조건 유형', max_length=50, blank=True)
    criteria_value = models.PositiveIntegerField('획득 조건 값', default=1)
    related_program = models.ForeignKey(
        'courses.LearningProgram',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='completion_badges',
        verbose_name='연결 과정',
    )
    is_active = models.BooleanField('활성화 여부', default=True)
    sort_order = models.PositiveIntegerField('정렬 순서', default=0)
    created_at = models.DateTimeField('생성일', auto_now_add=True)

    class Meta:
        verbose_name = '배지'
        verbose_name_plural = '배지'
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


class UserBadge(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='earned_badges', verbose_name='사용자')
    badge = models.ForeignKey(Badge, on_delete=models.CASCADE, related_name='awarded_users', verbose_name='배지')
    awarded_at = models.DateTimeField('획득일', auto_now_add=True)

    class Meta:
        verbose_name = '사용자 배지'
        verbose_name_plural = '사용자 배지'
        ordering = ['-awarded_at']
        unique_together = ('user', 'badge')

    def __str__(self):
        return f'{self.user.username} - {self.badge.name}'


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    if created and not hasattr(instance, '_skip_profile'):
        UserProfile.objects.get_or_create(user=instance)


class EmailChangeRequest(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='email_change_requests')
    new_email = models.EmailField('새 이메일 주소')
    token = models.CharField(max_length=64, unique=True, db_index=True)
    is_used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ['-created_at']
        verbose_name = '이메일 변경 요청'
        verbose_name_plural = '이메일 변경 요청'

    def __str__(self):
        return f'{self.user.username} -> {self.new_email}'

    @classmethod
    def issue(cls, user, new_email, hours=24):
        cls.objects.filter(user=user, is_used=False).update(is_used=True)
        return cls.objects.create(
            user=user,
            new_email=new_email,
            token=secrets.token_urlsafe(32),
            expires_at=timezone.now() + timedelta(hours=hours),
        )

    @property
    def is_expired(self):
        return timezone.now() > self.expires_at


class SignupEmailVerification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='signup_email_verifications')
    token = models.CharField(max_length=64, unique=True, db_index=True)
    is_used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ['-created_at']
        verbose_name = '가입 이메일 인증'
        verbose_name_plural = '가입 이메일 인증'

    def __str__(self):
        return f'{self.user.username} signup verification'

    @classmethod
    def issue(cls, user, hours=24):
        cls.objects.filter(user=user, is_used=False).update(is_used=True)
        return cls.objects.create(
            user=user,
            token=secrets.token_urlsafe(32),
            expires_at=timezone.now() + timedelta(hours=hours),
        )

    @property
    def is_expired(self):
        return timezone.now() > self.expires_at


def project_thumbnail_path(instance, filename):
    ext = filename.split('.')[-1]
    return f'thumbnails/{instance.slug}_{uuid.uuid4().hex[:8]}.{ext}'


def project_zip_path(instance, filename):
    return f'uploads/{instance.slug}_{uuid.uuid4().hex[:8]}.zip'


class Category(models.Model):
    name = models.CharField('카테고리명', max_length=50)
    icon = models.CharField('아이콘(이모지)', max_length=10, default='🎮')
    order = models.IntegerField('정렬순서', default=0)

    class Meta:
        verbose_name = '카테고리'
        verbose_name_plural = '카테고리'
        ordering = ['order']

    def __str__(self):
        return self.name


class Tag(models.Model):
    name = models.CharField('태그명', max_length=30, unique=True)

    class Meta:
        verbose_name = '태그'
        verbose_name_plural = '태그'

    def __str__(self):
        return self.name


class Project(models.Model):
    STATUS_CHOICES = [
        ('pending', '심사중'),
        ('approved', '승인됨'),
        ('rejected', '반려됨'),
    ]

    title = models.CharField('작품명', max_length=100)
    slug = models.CharField('슬러그', max_length=120, unique=True, blank=True)
    description = models.TextField('작품 소개', max_length=500)
    author = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='작성자')
    author_display_name = models.CharField('표시 이름 (예: 김민준 중2)', max_length=50)
    categories = models.ManyToManyField(Category, blank=True, verbose_name='카테고리')
    tags = models.ManyToManyField(Tag, blank=True, verbose_name='태그')

    thumbnail = models.ImageField('썸네일 1', upload_to=project_thumbnail_path, blank=True, null=True)
    thumbnail_2 = models.ImageField('썸네일 2', upload_to=project_thumbnail_path, blank=True, null=True)
    thumbnail_3 = models.ImageField('썸네일 3', upload_to=project_thumbnail_path, blank=True, null=True)
    thumbnail_emoji = models.CharField('썸네일 이모지', max_length=10, default='🎮')
    color = models.CharField('카드 배경색', max_length=7, default='#1a1a2e')
    accent = models.CharField('포인트 색상', max_length=7, default='#e94560')

    project_zip = models.FileField('작품 파일(ZIP)', upload_to=project_zip_path, blank=True, null=True)
    entry_file = models.CharField(
        '시작 파일명',
        max_length=100,
        default='index.html',
        help_text='ZIP 내부의 메인 파일명(예: index.html)',
    )
    project_path = models.CharField('압축 해제 경로', max_length=300, blank=True)
    external_url = models.URLField(
        '외부 링크 URL',
        max_length=500,
        blank=True,
        null=True,
        help_text='드라이브나 외부 저장소의 공유 링크를 사용할 수 있습니다.',
    )

    status = models.CharField('상태', max_length=10, choices=STATUS_CHOICES, default='pending')
    is_featured = models.BooleanField('추천 작품', default=False)
    play_count = models.PositiveIntegerField('플레이 수', default=0)

    created_at = models.DateTimeField('등록일', auto_now_add=True)
    updated_at = models.DateTimeField('수정일', auto_now=True)

    class Meta:
        verbose_name = '학생 작품'
        verbose_name_plural = '학생 작품'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.title} - {self.author_display_name}'

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.title, allow_unicode=True)
            if not base_slug:
                base_slug = uuid.uuid4().hex[:8]
            slug = base_slug
            counter = 1
            while Project.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f'{base_slug}-{counter}'
                counter += 1
            self.slug = slug

        if self.pk:
            try:
                old_instance = Project.objects.get(pk=self.pk)
                if old_instance.project_zip != self.project_zip:
                    self.project_path = ''
            except Project.DoesNotExist:
                pass

        super().save(*args, **kwargs)
        if self.project_zip and not self.project_path:
            self._extract_zip()

    def _extract_zip(self):
        if not self.project_zip:
            return

        extract_dir = os.path.join(settings.MEDIA_ROOT, 'projects', self.slug)
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir)
        os.makedirs(extract_dir, exist_ok=True)

        try:
            zip_file = self.project_zip.open('rb')
            try:
                zip_file.seek(0)
                with zipfile.ZipFile(zip_file) as zf:
                    zf.extractall(extract_dir)
            finally:
                zip_file.close()

            try:
                zip_path = self.project_zip.path
            except ValueError:
                zip_path = None

            self.project_path = f'projects/{self.slug}'
            Project.objects.filter(pk=self.pk).update(
                project_path=self.project_path,
                project_zip=None,
            )

            if zip_path and os.path.exists(zip_path):
                try:
                    os.remove(zip_path)
                except OSError:
                    pass
        except Exception as exc:
            print(f'ZIP 압축 해제 오류: {exc}')

    @property
    def play_url(self):
        if self.external_url:
            return self.external_url
        if self.project_path:
            return f'{settings.MEDIA_URL}{self.project_path}/{self.entry_file}'
        return ''

    @property
    def like_count(self):
        return self.likes.count()

    @property
    def bookmark_count(self):
        return self.bookmarks.count()

    def delete(self, *args, **kwargs):
        if self.project_path:
            extract_dir = os.path.join(settings.MEDIA_ROOT, self.project_path)
            if os.path.exists(extract_dir):
                shutil.rmtree(extract_dir)

        try:
            if self.project_zip and self.project_zip.path and os.path.isfile(self.project_zip.path):
                os.remove(self.project_zip.path)
        except (ValueError, FileNotFoundError):
            pass

        for thumb_field in (self.thumbnail, self.thumbnail_2, self.thumbnail_3):
            try:
                if thumb_field and thumb_field.path and os.path.isfile(thumb_field.path):
                    os.remove(thumb_field.path)
            except (ValueError, FileNotFoundError):
                pass

        super().delete(*args, **kwargs)


class ScheduleEvent(models.Model):
    EVENT_TYPE_HOLIDAY = 'holiday'
    EVENT_TYPE_ACADEMIC = 'academic'
    EVENT_TYPE_COMPETITION = 'competition'
    EVENT_TYPE_SEMINAR = 'seminar'
    EVENT_TYPE_CERTIFICATION = 'certification'
    EVENT_TYPE_CHOICES = [
        (EVENT_TYPE_HOLIDAY, '휴원'),
        (EVENT_TYPE_ACADEMIC, '정규수업'),
        (EVENT_TYPE_SEMINAR, '특강/세미나'),
        (EVENT_TYPE_COMPETITION, '대회'),
        (EVENT_TYPE_CERTIFICATION, '자격시험'),
    ]

    title = models.CharField('일정명', max_length=120)
    description = models.TextField('상세 설명', blank=True)
    
    # 일반 일정용 (대회, 특강 등)
    start_date = models.DateTimeField('시작일시', null=True, blank=True)
    end_date = models.DateTimeField('종료일시', null=True, blank=True)
    
    # 정규수업 등 반복 일정용
    days_of_week = models.CharField('반복 요일', max_length=50, blank=True, help_text='0:일, 1:월, 2:화, 3:수, 4:목, 5:금, 6:토 (콤마로 구분)')
    start_time = models.TimeField('시작 시간', null=True, blank=True)
    end_time = models.TimeField('종료 시간', null=True, blank=True)

    event_type = models.CharField('일정 유형', max_length=20, choices=EVENT_TYPE_CHOICES, default=EVENT_TYPE_ACADEMIC)
    competition_base_name = models.CharField('대회 기본명 (회차 제외)', max_length=120, blank=True, help_text='예: 전국 학생 코딩 경진 대회')
    competition_edition = models.PositiveSmallIntegerField('회차', null=True, blank=True, help_text='예: 4 → 제4회')
    external_url = models.URLField('링크 URL', max_length=500, blank=True, help_text='대회페이지나 관련 자료 링크')
    image = models.ImageField('이미지 (포스터)', upload_to='schedule/posters/', blank=True, null=True)
    is_active = models.BooleanField('노출 여부', default=True)

    class Meta:
        verbose_name = '학원 일정'
        verbose_name_plural = '학원 일정'
        ordering = ['start_date', 'start_time', 'title']

    def __str__(self):
        if self.start_date:
            return f'{self.title} ({self.start_date:%Y.%m.%d %H:%M})'
        elif self.start_time:
            return f'{self.title} (반복: {self.start_time:%H:%M})'
        return self.title


class ScheduleAttachment(models.Model):
    event = models.ForeignKey(ScheduleEvent, on_delete=models.CASCADE, related_name='attachments', verbose_name='일정')
    file = models.FileField('첨부 파일', upload_to='schedule/attachments/')
    uploaded_at = models.DateTimeField('등록일', auto_now_add=True)

    class Meta:
        verbose_name = '첨부 파일'
        verbose_name_plural = '첨부 파일'
        ordering = ['uploaded_at']

    def __str__(self):
        return self.file.name.split('/')[-1]


class SchoolClass(models.Model):
    name = models.CharField('수업명', max_length=120)
    teacher = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='teaching_classes', verbose_name='담당 강사',
    )
    days_of_week = models.CharField('수업 요일', max_length=50, blank=True, help_text='0:일, 1:월, 2:화, 3:수, 4:목, 5:금, 6:토 (콤마로 구분)')
    duration_minutes = models.PositiveIntegerField('수업 시간(분)', default=90)
    start_time = models.TimeField('시작 시간', null=True, blank=True)
    end_time = models.TimeField('종료 시간', null=True, blank=True, help_text='시작 시간 + 수업 시간(분)으로 자동 계산됩니다.')
    regular_fee = models.PositiveIntegerField('정가 (월, 원)', default=0)
    tuition_fee = models.PositiveIntegerField('할인가 (월, 원)', default=0)
    description = models.TextField('설명', blank=True)
    is_active = models.BooleanField('운영 중', default=True)
    show_on_schedule = models.BooleanField('정규수업 일정에 표시', default=False, help_text='체크하면 학원 일정(정규수업) 페이지에 자동으로 표시됩니다.')
    schedule_event = models.OneToOneField(
        'ScheduleEvent', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='school_class', verbose_name='연결된 일정',
    )
    created_at = models.DateTimeField('등록일', auto_now_add=True)
    display_order = models.IntegerField('표시 순서', default=0)
    monthly_sessions = models.PositiveIntegerField(
        '월 기본 출석 횟수', default=8,
        help_text='수업비를 이 횟수로 나눠 회당 단가를 계산합니다 (결석 차감에 사용).',
    )

    class Meta:
        verbose_name = '수업'
        verbose_name_plural = '수업'
        ordering = ['display_order', 'name']

    def __str__(self):
        return self.name

    @property
    def student_count(self):
        return self.enrollments.filter(is_active=True).count()

    DAY_LABELS = {'0': '일', '1': '월', '2': '화', '3': '수', '4': '목', '5': '금', '6': '토'}

    @property
    def days_display(self):
        if not self.days_of_week:
            return ''
        order = ['1', '2', '3', '4', '5', '6', '0']
        codes = set(self.days_of_week.split(','))
        return '/'.join(self.DAY_LABELS[c] for c in order if c in codes)

    @property
    def per_session_fee(self):
        if not self.monthly_sessions:
            return 0
        return self.tuition_fee // self.monthly_sessions

    def per_session_fee_after(self, discount=0):
        """기본할인을 뺀 수업비를 월 출석 횟수로 나눈 1회 단가. 결석 1회당 차감액으로 쓴다.
        예) 수업비 140,000원 - 기본할인 5,000원 = 135,000원 ÷ 4회 = 33,750원"""
        if not self.monthly_sessions:
            return 0
        return max(self.tuition_fee - max(int(discount or 0), 0), 0) // self.monthly_sessions

    # 한 달 결석분에서 차감해 주는 최대 횟수: (수업명에 들어 있는 말, 횟수). 해당하지 않는 반은 제한이 없다.
    #  맞춤성장: 보강이 우선이고(결석한 달 안에서만), 보강하지 못한 결석만 1회까지 차감한다.
    #  집중성장: 수업비를 많이 낮춘 반이라 보강은 해 주되 차감하지 않는다 (0회).
    ABSENCE_LIMITS = (('맞춤성장', 1), ('집중성장', 0))
    # 2027년 1월 청구서(납부 기한 기준)부터 위 횟수를 적용한다. 그 전 청구서에는 예전 횟수를 쓴다.
    ABSENCE_RULE_START = datetime.date(2027, 1, 1)
    ABSENCE_LIMITS_BEFORE = (('맞춤성장', 2), ('집중성장', 1))

    def absence_limit_on(self, due_date):
        """납부 기한이 due_date 인 청구서의 결석 차감 최대 횟수. 제한이 없으면 None."""
        rules = self.ABSENCE_LIMITS if due_date >= self.ABSENCE_RULE_START else self.ABSENCE_LIMITS_BEFORE
        return next((limit for keyword, limit in rules if keyword in self.name), None)

    @property
    def absence_limit(self):
        """오늘 만드는 청구서에 적용되는 상한."""
        return self.absence_limit_on(timezone.localdate())

    def deductible_absences(self, count, due_date):
        """결석 count 회 중 수업비에서 차감하는 횟수."""
        limit = self.absence_limit_on(due_date)
        return count if limit is None else min(count, limit)


class ClassEnrollment(models.Model):
    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name='enrollments', verbose_name='수업')
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name='class_enrollments', verbose_name='학생')
    enrolled_at = models.DateField('배정일', auto_now_add=True)
    is_active = models.BooleanField('수강 중', default=True)
    discount_reason = models.CharField('할인 사유', max_length=50, blank=True)
    discount_amount = models.PositiveIntegerField('할인 금액(원)', default=0, help_text='청구서 생성 시 매달 차감됩니다.')

    class Meta:
        verbose_name = '수업 배정'
        verbose_name_plural = '수업 배정'
        unique_together = ('school_class', 'student')
        ordering = ['-enrolled_at']

    def __str__(self):
        return f'{self.student.username} - {self.school_class.name}'


class AbsencePolicyConsent(models.Model):
    """학원비 결제 화면의 결석·보강 안내에 동의한 기록. 한 번 동의하면 같은 반 종류·같은 안내(version)에는 다시 묻지 않는다."""
    VERSION = 1   # 안내 내용(규칙)이 바뀌어 다시 동의를 받아야 하면 올린다
    KIND_MATCHING = 'matching'
    KIND_INTENSIVE = 'intensive'
    KIND_CHOICES = [(KIND_MATCHING, '맞춤성장반'), (KIND_INTENSIVE, '집중성장반')]

    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name='absence_policy_consents', verbose_name='학생')
    class_kind = models.CharField('반 종류', max_length=12, choices=KIND_CHOICES)
    version = models.PositiveIntegerField('안내 버전', default=VERSION)
    agreed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                  verbose_name='동의한 계정', help_text='로그인 없이 결제 링크에서 동의했으면 비어 있습니다.')
    agreed_at = models.DateTimeField('동의 일시', auto_now_add=True)

    class Meta:
        verbose_name = '결석·보강 안내 동의'
        verbose_name_plural = '결석·보강 안내 동의'
        unique_together = ('student', 'class_kind', 'version')
        ordering = ['-agreed_at']

    def __str__(self):
        return f'{self.student.username} - {self.get_class_kind_display()}'


class ClassDiscountType(models.Model):
    """수업 배정 시 고르는 할인 사유 (관리자가 추가/수정/삭제). amount 가 0이면 금액을 직접 입력받는 유형."""
    name = models.CharField('할인 사유', max_length=30, unique=True)
    amount = models.PositiveIntegerField('할인 금액(원)', default=0, help_text='0이면 배정할 때 금액을 직접 입력합니다.')
    display_order = models.PositiveIntegerField('표시 순서', default=0)
    is_absence = models.BooleanField('결석차감 유형', default=False,
                                     help_text='체크하면 금액 대신 "결석 횟수 × 1회 수업비"로 계산합니다. (추가할인에서만 사용)')
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    class Meta:
        verbose_name = '할인 사유'
        verbose_name_plural = '할인 사유'
        ordering = ['display_order', 'id']

    def __str__(self):
        return f'{self.name} ({self.amount:,}원)' if self.amount else f'{self.name} (직접 입력)'


class ClassAttendance(models.Model):
    enrollment = models.ForeignKey(ClassEnrollment, on_delete=models.CASCADE, related_name='attendance_records', verbose_name='수업 배정')
    date = models.DateField('수업일')
    is_present = models.BooleanField('출석', default=True)
    note = models.CharField('비고', max_length=100, blank=True)
    makeup_request = models.CharField('보강 희망', max_length=60, blank=True,
                                      help_text='학부모가 결석 사유와 함께 알린 보강 가능 여부와 희망 시간')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '수업 출석'
        verbose_name_plural = '수업 출석'
        unique_together = ('enrollment', 'date')
        ordering = ['-date']

    def __str__(self):
        return f'{self.enrollment.student.username} - {self.date} ({"출석" if self.is_present else "결석"})'


class TuitionInvoice(models.Model):
    STATUS_UNPAID = 'unpaid'
    STATUS_PAID = 'paid'
    STATUS_CANCELED = 'canceled'
    STATUS_CHOICES = [
        (STATUS_UNPAID, '미납'),
        (STATUS_PAID, '완납'),
        (STATUS_CANCELED, '취소'),
    ]

    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name='tuition_invoices', verbose_name='학생')
    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name='invoices', verbose_name='수업')
    amount = models.PositiveIntegerField('청구 금액(원)')
    base_amount = models.PositiveIntegerField('정상 수업비(원)', default=0, help_text='결석 차감 전 기본 수업비')
    absence_count = models.PositiveIntegerField('전월 결석 횟수', default=0)
    absence_deduction = models.PositiveIntegerField('결석 차감액(원)', default=0)
    absence_prededucted = models.BooleanField('전월 미리 차감', default=False,
                                              help_text='결석 차감을 이미 앞서 반영했다고 보고 이번 청구서에서는 차감하지 않음(차감 0원)')
    due_date = models.DateField('납부 기한')
    status = models.CharField('상태', max_length=10, choices=STATUS_CHOICES, default=STATUS_UNPAID)
    paid_at = models.DateTimeField('결제 완료 일시', null=True, blank=True)
    portone_payment_id = models.CharField('포트원 결제건 ID', max_length=100, unique=True, blank=True)
    portone_pay_method = models.CharField('결제 수단', max_length=30, blank=True)
    discount_reason = models.CharField('기본할인 사유', max_length=50, blank=True)
    discount_amount = models.PositiveIntegerField('기본할인 금액(원)', default=0)
    extra_discount_reason = models.CharField('추가할인 사유(이번 달만)', max_length=50, blank=True)
    extra_discount_amount = models.PositiveIntegerField('추가할인 금액(원)', default=0)
    extra_absence_count = models.PositiveIntegerField('추가할인 결석 횟수', default=0)
    canceled_at = models.DateTimeField('취소 일시', null=True, blank=True)
    cancel_reason = models.CharField('취소 사유', max_length=100, blank=True)
    refunded_amount = models.PositiveIntegerField('환불 금액(원)', default=0)
    canceled_payment_id = models.CharField('취소된 포트원 결제건 ID', max_length=100, blank=True,
                                           help_text='취소·환불된 결제건. 취소 후에는 새 결제건 ID가 발급됩니다.')
    pay_token = models.CharField('결제 링크 토큰', max_length=64, unique=True, null=True, blank=True, editable=False,
                                 help_text='학부모에게 보내는 로그인 없는 결제 링크용 추측 불가 토큰')
    created_at = models.DateTimeField('생성일', auto_now_add=True)

    class Meta:
        verbose_name = '학원비 청구서'
        verbose_name_plural = '학원비 청구서'
        ordering = ['-due_date', '-created_at']

    def __str__(self):
        return f'{self.student.username} - {self.school_class.name} ({self.due_date})'

    @property
    def billing_period_label(self):
        return f'{self.due_date.year}년 {self.due_date.month}월'

    @property
    def absence_limit(self):
        return self.school_class.absence_limit_on(self.due_date)

    @property
    def absence_label(self):
        """청구서에 보이는 결석 설명. 상한 때문에 일부만 차감했으면 몇 회를 차감했는지 함께 알린다.
        (상한이 없던 때에 더 많이 차감한 예전 청구서는 결석 횟수만 보여 준다)"""
        klass = self.school_class
        limit = self.absence_limit
        if limit is not None and self.absence_count > limit and self.absence_deduction and klass.monthly_sessions:
            fee = max((self.base_amount or klass.tuition_fee) - self.discount_amount, 0)
            if self.absence_deduction <= fee // klass.monthly_sessions * limit:
                return f'결석 {self.absence_count}회 중 {limit}회 차감'
        return f'결석 {self.absence_count}회'

    @property
    def attended_count(self):
        return max(self.school_class.monthly_sessions - self.absence_count, 0)

    def save(self, *args, **kwargs):
        if not self.portone_payment_id:
            self.portone_payment_id = f'tuition-{uuid.uuid4().hex}'
        super().save(*args, **kwargs)

    def ensure_pay_token(self):
        """결제 링크 토큰이 없으면 만들어 저장하고 돌려준다 (기존 청구서는 발송 시점에 생성)"""
        if not self.pay_token:
            self.pay_token = secrets.token_urlsafe(24)
            self.save(update_fields=['pay_token'])
        return self.pay_token


class NotificationLog(models.Model):
    """학부모 카카오 알림톡 발송 기록 (중복 발송 방지 + 관리자 확인용)"""
    KIND_ATTENDANCE = 'attendance'
    KIND_INVOICE = 'invoice'
    KIND_REMINDER = 'reminder'
    KIND_ABSENCE = 'absence'
    KIND_CHOICES = [
        (KIND_ATTENDANCE, '출석 알림'),
        (KIND_INVOICE, '학원비 청구 안내'),
        (KIND_REMINDER, '학원비 미납 안내'),
        (KIND_ABSENCE, '미출석 안내'),
    ]
    STATUS_SENT = 'sent'
    STATUS_FAILED = 'failed'
    STATUS_SKIPPED = 'skipped'
    STATUS_DRYRUN = 'dry_run'
    STATUS_CHOICES = [
        (STATUS_SENT, '발송 완료'),
        (STATUS_FAILED, '발송 실패'),
        (STATUS_SKIPPED, '건너뜀'),
        (STATUS_DRYRUN, '테스트(미발송)'),
    ]

    kind = models.CharField('종류', max_length=12, choices=KIND_CHOICES)
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notification_logs', verbose_name='학생')
    invoice = models.ForeignKey(TuitionInvoice, on_delete=models.CASCADE, null=True, blank=True,
                                related_name='notification_logs', verbose_name='청구서')
    target_date = models.DateField('대상 날짜', null=True, blank=True, help_text='출석 알림이면 출석일')
    phone = models.CharField('수신 번호', max_length=20, blank=True)
    status = models.CharField('상태', max_length=10, choices=STATUS_CHOICES)
    detail = models.CharField('상세', max_length=300, blank=True)
    created_at = models.DateTimeField('기록일', auto_now_add=True)

    class Meta:
        verbose_name = '알림톡 발송 기록'
        verbose_name_plural = '알림톡 발송 기록'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['kind', 'student', 'target_date'])]

    def __str__(self):
        return f'{self.get_kind_display()} → {self.student.username} ({self.get_status_display()})'


class TuitionBatchPayment(models.Model):
    """학부모가 연결된 여러 자녀의 미납 청구서를 한 번에 결제할 때 쓰는 묶음 결제 단위"""
    payer = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='tuition_batch_payments',
                              verbose_name='결제자(학부모)', help_text='알림톡 결제 링크로 로그인 없이 결제한 경우 비어 있음')
    invoices = models.ManyToManyField(TuitionInvoice, related_name='batch_payments', verbose_name='포함된 청구서')
    amount = models.PositiveIntegerField('결제 금액(원)')
    status = models.CharField('상태', max_length=10, choices=TuitionInvoice.STATUS_CHOICES, default=TuitionInvoice.STATUS_UNPAID)
    portone_payment_id = models.CharField('포트원 결제건 ID', max_length=100, unique=True, blank=True)
    portone_pay_method = models.CharField('결제 수단', max_length=30, blank=True)
    paid_at = models.DateTimeField('결제 완료 일시', null=True, blank=True)
    created_at = models.DateTimeField('생성일', auto_now_add=True)

    class Meta:
        verbose_name = '학원비 일괄결제'
        verbose_name_plural = '학원비 일괄결제'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.payer.username if self.payer else "링크 결제"} 일괄결제 {self.amount}원'

    def save(self, *args, **kwargs):
        if not self.portone_payment_id:
            self.portone_payment_id = f'tuition-batch-{uuid.uuid4().hex}'
        super().save(*args, **kwargs)


class ParentChildLink(models.Model):
    parent = models.ForeignKey(User, on_delete=models.CASCADE, related_name='child_links', verbose_name='학부모')
    child = models.ForeignKey(User, on_delete=models.CASCADE, related_name='parent_links', verbose_name='자녀(학생)')
    linked_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name='연결한 관리자')
    created_at = models.DateTimeField('연결일', auto_now_add=True)

    class Meta:
        verbose_name = '학부모-자녀 연결'
        verbose_name_plural = '학부모-자녀 연결'
        unique_together = ('parent', 'child')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.parent.username} → {self.child.username}'


CONSULT_INTERESTS = ['블록코딩(스크래치)', '파이썬 코딩', '로봇 코딩', 'AI 활용·인공지능', 'AICE 자격증', '대회·공모전 준비', '잘 모르겠어요']
CONSULT_DAYS = ['월', '화', '수', '목', '금', '토']
CONSULT_EXPERIENCE = ['처음이에요', '조금 해봤어요', '꽤 해봤어요']
CONSULT_TIMES = ['오전', '오후', '저녁', '상관없어요']
CONSULT_METHODS = ['전화 상담', '방문 상담', '카카오톡 상담', '상관없어요']
CONSULT_REFERRALS = SIGNUP_SOURCE_CHOICES + ['기타']


class ConsultInquiry(models.Model):
    APPLICANT_SELF = 'self'
    APPLICANT_PARENT = 'parent'
    APPLICANT_CHOICES = [
        (APPLICANT_SELF, '본인'),
        (APPLICANT_PARENT, '학부모'),
    ]

    applicant_type = models.CharField('신청자 구분', max_length=10, choices=APPLICANT_CHOICES, default=APPLICANT_SELF)
    name = models.CharField('이름', max_length=50)
    age_or_grade = models.CharField('나이/학년', max_length=30, blank=True, help_text='본인 신청일 때만 사용')
    children_info = models.JSONField(
        '자녀 정보', default=list, blank=True,
        help_text='학부모 신청일 때 사용. [{"name": "자녀이름", "age": "나이/학년"}, ...]',
    )
    phone_number = models.CharField('연락처', max_length=20)
    message = models.TextField('문의 내용', blank=True)
    finder_track = models.CharField('프로그램 찾기 추천 트랙', max_length=50, blank=True)
    # 상담에 도움이 되는 추가 정보 (모두 선택 입력)
    address = models.CharField('주소', max_length=200, blank=True)
    interest_areas = models.CharField('관심 수업', max_length=200, blank=True, help_text='여러 개 선택 시 콤마로 구분')
    experience = models.CharField('코딩·로봇 경험', max_length=30, blank=True)
    preferred_days = models.CharField('희망 수업 요일', max_length=50, blank=True)
    preferred_time = models.CharField('희망 시간대', max_length=30, blank=True)
    consult_method = models.CharField('희망 상담 방식', max_length=30, blank=True)
    referral_source = models.CharField('알게 된 경로', max_length=30, blank=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='consult_inquiries', verbose_name='작성 회원')
    is_handled = models.BooleanField('처리 완료', default=False)
    created_at = models.DateTimeField('접수일', auto_now_add=True)

    class Meta:
        verbose_name = '상담 문의'
        verbose_name_plural = '상담 문의'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.phone_number})'


class KakaoNotifyToken(models.Model):
    """관리자 본인의 '카카오톡 나에게 보내기' 알림용 OAuth 토큰 (신규 상담 문의 알림 발송용)"""
    label = models.CharField('라벨', max_length=50, default='기본')
    access_token = models.TextField('액세스 토큰')
    refresh_token = models.TextField('리프레시 토큰')
    expires_at = models.DateTimeField('액세스 토큰 만료일시')
    is_active = models.BooleanField('사용 중', default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '카카오 알림 토큰'
        verbose_name_plural = '카카오 알림 토큰'

    def __str__(self):
        return f'{self.label} (만료: {self.expires_at:%Y-%m-%d %H:%M})'


class Like(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='likes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'project')
        verbose_name = '좋아요'
        verbose_name_plural = '좋아요'


class Bookmark(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='bookmarks')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'project')
        verbose_name = '즐겨찾기'
        verbose_name_plural = '즐겨찾기'


class ProjectScore(models.Model):
    """플레이존 게임의 공유 순위표: 로그인한 회원마다 작품별 최고 기록 하나(높을수록 좋음)"""
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='scores')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='project_scores')
    score = models.FloatField('최고 기록')
    updated_at = models.DateTimeField('기록 갱신일', auto_now=True)

    class Meta:
        unique_together = ('project', 'user')
        ordering = ['-score', 'updated_at']
        verbose_name = '게임 순위 기록'
        verbose_name_plural = '게임 순위 기록'

    def __str__(self):
        return f'{self.project.title} - {self.user.username}: {self.score}'


class Notice(models.Model):
    title = models.CharField('제목', max_length=200)
    content = models.TextField('내용')
    author = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='작성자')
    created_at = models.DateTimeField('작성일', auto_now_add=True)
    updated_at = models.DateTimeField('수정일', auto_now=True)
    view_count = models.PositiveIntegerField('조회수', default=0)
    is_pinned = models.BooleanField('상단 고정', default=False)
    attachment = models.FileField('첨부파일', upload_to='notices/', blank=True, null=True)

    class Meta:
        verbose_name = '공지사항'
        verbose_name_plural = '공지사항'
        ordering = ['-is_pinned', '-created_at']

    def __str__(self):
        return self.title


class Award(models.Model):
    title = models.CharField('제목 (게시물용)', max_length=200, blank=True, null=True)
    student_name = models.CharField('학생 이름', max_length=50)
    competition_type = models.ForeignKey(
        'CompetitionType',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='awards',
        verbose_name='대회종류'
    )
    competition_year = models.PositiveSmallIntegerField('대회년도', blank=True, null=True)
    competition_name = models.CharField('대회명', max_length=100)
    division = models.CharField('부문', max_length=100, blank=True, null=True)
    award_name = models.CharField('상격 (예: 대상, 금상)', max_length=50)
    organization = models.CharField('수여기관', max_length=100, blank=True, null=True)
    date_awarded = models.DateField('수상일자')
    thumbnail = models.ImageField('대표 이미지', upload_to='awards/', blank=True, null=True)
    content = models.TextField('내용', blank=True)
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    def save(self, *args, **kwargs):
        if self.competition_type:
            self.competition_name = self.competition_type.name
            if not self.organization and self.competition_type.organization:
                self.organization = self.competition_type.organization
        if not self.title:
            self.title = f"[{self.competition_name}] {self.student_name} {self.award_name} 수상"
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = '대회수상'
        verbose_name_plural = '대회수상'
        ordering = ['-date_awarded', '-created_at']

    def __str__(self):
        return f"{self.student_name} - {self.competition_name} ({self.award_name})"

    @property
    def masked_name(self):
        if not self.student_name:
            return ""
        if len(self.student_name) == 2:
            return self.student_name[0] + "*"
        elif len(self.student_name) > 2:
            return self.student_name[0] + "*" * (len(self.student_name) - 2) + self.student_name[-1]
        return self.student_name


class Certification(models.Model):
    title = models.CharField('제목 (게시물용)', max_length=200, blank=True, null=True)
    student_name = models.CharField('학생 이름', max_length=50)
    cert_info = models.ForeignKey(
        'CertInfo',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='certifications',
        verbose_name='자격종류'
    )
    cert_name = models.CharField('자격증명', max_length=100)
    grade = models.CharField('급수', max_length=50, blank=True, default='')
    issuer = models.CharField('발급기관', max_length=100, blank=True, null=True)
    date_acquired = models.DateField('취득일자')
    thumbnail = models.ImageField('자격증/배지 이미지', upload_to='certs/', blank=True, null=True)
    content = models.TextField('내용', blank=True)
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    def save(self, *args, **kwargs):
        if self.cert_info:
            self.cert_name = self.cert_info.name
            if not self.issuer and self.cert_info.issuer:
                self.issuer = self.cert_info.issuer
        if not self.title:
            self.title = f"[{self.cert_name}] {self.student_name} 자격 취득"
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = '자격취득'
        verbose_name_plural = '자격취득'
        ordering = ['-date_acquired', '-created_at']

    def __str__(self):
        return f"{self.student_name} - {self.cert_name}"

    @property
    def masked_name(self):
        if not self.student_name:
            return ""
        if len(self.student_name) == 2:
            return self.student_name[0] + "*"
        elif len(self.student_name) > 2:
            return self.student_name[0] + "*" * (len(self.student_name) - 2) + self.student_name[-1]
        return self.student_name


class CertInfo(models.Model):
    CATEGORY_CHOICES = [
        ('ai',           'AI'),
        ('block_coding', '블록코딩'),
        ('python',       '파이썬코딩'),
        ('robot',        '로봇'),
        ('doc_work',     '문서작업'),
    ]
    GRADE_KEYS = ['kids_5_7', 'elem_1_2', 'elem_3_4', 'elem_5_6', 'mid_high', 'adult']

    name = models.CharField('자격증명', max_length=100)
    display_name = models.CharField('카드 표시명', max_length=150, blank=True, default='',
        help_text='목록 카드에 표시할 이름 (비워두면 name 사용). 예) COS Entry 1~4급')
    is_national_cert = models.BooleanField('국가공인 자격증', default=False)
    issuer = models.CharField('발급기관', max_length=100, blank=True, null=True)
    description = models.TextField('자격내용 및 소개', blank=True, null=True)
    grade_info = models.JSONField('등급표 (JSON)', blank=True, null=True,
        help_text='[{"grade":"3급","content":"평가내용","target":"추천대상"}, ...]')
    thumbnail = models.ImageField('대표 이미지(로고 등)', upload_to='certinfo/', blank=True, null=True)
    link = models.URLField('관련 링크', blank=True, null=True)
    order = models.IntegerField('정렬순서', default=0)
    category = models.CharField('분류', max_length=20, choices=CATEGORY_CHOICES, blank=True, null=True)
    target_grades = models.CharField('대상 학년(콤마구분)', max_length=200, blank=True, default='',
        help_text='ex) elem_1_2,elem_3_4')
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    class Meta:
        verbose_name = '자격종류'
        verbose_name_plural = '자격종류'
        ordering = ['order', '-created_at']

    def __str__(self):
        return self.name

    def target_grade_list(self):
        return [g.strip() for g in self.target_grades.split(',') if g.strip()]


class CompetitionType(models.Model):
    name = models.CharField('대회명', max_length=100)
    organization = models.CharField('주최/주관', max_length=100, blank=True, null=True)
    description = models.TextField('대회 소개', blank=True, null=True)
    thumbnail = models.ImageField('대표 이미지(포스터/로고)', upload_to='competition_types/', blank=True, null=True)
    link = models.URLField('관련 링크', blank=True, null=True)
    order = models.IntegerField('정렬순서', default=0)
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    class Meta:
        verbose_name = '대회종류'
        verbose_name_plural = '대회종류'
        ordering = ['order', '-created_at']

    def __str__(self):
        return self.name


class Fair(models.Model):
    title = models.CharField('행사명', max_length=200)
    organizer = models.CharField('주최/주관', max_length=100, blank=True)
    location = models.CharField('장소', max_length=150, blank=True)
    start_date = models.DateField('시작일', null=True, blank=True)
    end_date = models.DateField('종료일', null=True, blank=True)
    thumbnail = models.ImageField('포스터/대표 이미지', upload_to='fairs/', blank=True, null=True)
    link = models.URLField('관련 링크', blank=True, null=True)
    description = models.TextField('소개 및 상세 설명', blank=True)
    is_active = models.BooleanField('노출 여부', default=True)
    is_crawled = models.BooleanField('자동 수집', default=False, editable=False)
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    class Meta:
        verbose_name = '박람회·축제'
        verbose_name_plural = '박람회·축제'
        ordering = ['start_date', '-created_at']

    def __str__(self):
        return self.title

    @property
    def d_day(self):
        from django.utils import timezone
        import datetime
        if not self.start_date:
            return None
        today = timezone.localdate() if timezone.is_aware(timezone.now()) else datetime.date.today()
        delta = self.start_date - today
        return delta.days

    @property
    def is_recently_added(self):
        from django.utils import timezone
        if not self.created_at:
            return False
        return (timezone.now() - self.created_at) <= timedelta(days=3)

    @property
    def is_past(self):
        from django.utils import timezone
        import datetime
        today = timezone.localdate() if timezone.is_aware(timezone.now()) else datetime.date.today()
        ref_date = self.end_date or self.start_date
        if not ref_date:
            return False
        return ref_date < today


class FairSource(models.Model):
    name = models.CharField('사이트 이름', max_length=60)
    url = models.CharField('수집할 페이지 주소', max_length=500)
    is_active = models.BooleanField('자동 수집', default=True)
    last_crawled_at = models.DateTimeField('마지막 수집', null=True, blank=True)
    last_result = models.CharField('마지막 결과', max_length=300, blank=True)

    class Meta:
        verbose_name = '박람회 수집 링크'
        verbose_name_plural = '박람회 수집 링크'
        ordering = ['id']

    def __str__(self):
        return self.name


class Contest(models.Model):
    title = models.CharField('공모전명', max_length=200)
    organizer = models.CharField('주최/주관', max_length=100)
    category = models.CharField('분야', max_length=100, help_text='AI, 게임, 코딩, 로봇, 소프트웨어 등 콤마(,)로 구분')
    target_audience = models.CharField('참가 대상', max_length=100)
    start_date = models.DateField('접수 시작일', null=True, blank=True)
    end_date = models.DateField('접수 마감일', null=True, blank=True)
    thumbnail = models.ImageField('포스터/대표 이미지', upload_to='contests/', blank=True, null=True)
    link = models.URLField('관련 링크', blank=True, null=True)
    description = models.TextField('공모전 소개 및 상세 설명', blank=True)
    is_active = models.BooleanField('노출 여부', default=True)
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    class Meta:
        verbose_name = '추천 공모전'
        verbose_name_plural = '추천 공모전'
        ordering = ['end_date', '-created_at']

    def __str__(self):
        return self.title

    @property
    def d_day(self):
        from django.utils import timezone
        import datetime
        if not self.end_date:
            return None
        today = timezone.localdate() if timezone.is_aware(timezone.now()) else datetime.date.today()
        delta = self.end_date - today
        return delta.days

    @property
    def category_list(self):
        if not self.category:
            return []
        return [c.strip() for c in self.category.split(',') if c.strip()]

    @property
    def is_recently_added(self):
        from django.utils import timezone
        if not self.created_at:
            return False
        return (timezone.now() - self.created_at) <= timedelta(days=3)


class Attendance(models.Model):
    TYPE_ACCESS = 'access'   # 집 등 학원 밖에서 로그인 (접속)
    TYPE_PRESENT = 'present'  # 학원에서 로그인 + 오늘이 정규 수업일 (출석)
    TYPE_MAKEUP = 'makeup'    # 학원에서 로그인 + 오늘이 정규 수업일이 아님 (보강)
    TYPE_PLANNED = 'planned'  # 관리자가 시간을 잡아 둔 보강, 아직 등원 전 (출석으로 세지 않는다)
    TYPE_CHOICES = [
        (TYPE_ACCESS, '접속'),
        (TYPE_PRESENT, '출석'),
        (TYPE_MAKEUP, '보강'),
        (TYPE_PLANNED, '보강 예정'),
    ]
    CHECKIN_TYPES = (TYPE_ACCESS, TYPE_PRESENT, TYPE_MAKEUP)   # 학생이 직접 남길 수 있는 구분

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='attendances', verbose_name='학생')
    date = models.DateField('출석일', default=timezone.localdate)
    is_present = models.BooleanField('출석 여부', default=True)
    attendance_type = models.CharField('구분', max_length=10, choices=TYPE_CHOICES, default=TYPE_ACCESS)
    makeup_start = models.TimeField('보강 시작', null=True, blank=True)
    makeup_end = models.TimeField('보강 끝', null=True, blank=True)
    makeup_for = models.DateField('보강 대상 결석일', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = '출석 기록'
        verbose_name_plural = '출석 기록'
        unique_together = ('user', 'date')
        ordering = ['-date']

    def __str__(self):
        return f"{self.user.username} - {self.date:%Y-%m-%d} {self.get_attendance_type_display()}"


class AvatarDraft(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='avatar_draft')
    data = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '아바타 임시저장'
        verbose_name_plural = '아바타 임시저장'

    def __str__(self):
        return f"{self.user.username} 아바타 초안"


class SelfExplorationDraft(models.Model):
    """'자기탐색' 도구 임시저장 (my_avatar/AvatarDraft를 복제한 독립 페이지, 서로 영향 없음)"""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='self_exploration_draft')
    data = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '자기탐색 임시저장'
        verbose_name_plural = '자기탐색 임시저장'

    def __str__(self):
        return f"{self.user.username} 자기탐색 초안"


# '학원입니까?' 모달은 로그인 시점이 아니라 매 요청마다 arcade.context_processors.checkin_modal에서
# "오늘 출석 기록이 아직 없는가"를 직접 확인해 표시 여부를 정한다(새로고침으로 건너뛰지 못하도록).
# 로그인 자체는 더 이상 어떤 출석 기록도 만들지 않는다.


class SiteConfig(models.Model):
    key = models.CharField('키', max_length=100, unique=True)
    value = models.TextField('값', blank=True)

    class Meta:
        verbose_name = '사이트 설정'
        verbose_name_plural = '사이트 설정'

    def __str__(self):
        return self.key

    @classmethod
    def get_value(cls, key, default=None):
        try:
            return cls.objects.get(key=key).value
        except cls.DoesNotExist:
            return default

    @classmethod
    def set_value(cls, key, value):
        cls.objects.update_or_create(key=key, defaults={'value': str(value)})

    @classmethod
    def delete_key(cls, key):
        cls.objects.filter(key=key).delete()


class NavItem(models.Model):
    SECTION_NOTICES = 'notices'
    SECTION_LEARNING = 'learning'
    SECTION_CHOICES = [
        (SECTION_NOTICES, '공지/일정'),
        (SECTION_LEARNING, '클래스'),
    ]

    section = models.CharField('섹션', max_length=20, choices=SECTION_CHOICES)
    emoji = models.CharField('이모지', max_length=10, default='')
    name = models.CharField('메뉴 이름', max_length=50)
    url_name = models.CharField('URL 이름', max_length=100, blank=True,
                                help_text='Django URL 이름 (예: board_notice, ai_favorites)')
    url_extra = models.CharField('URL 추가', max_length=200, blank=True,
                                 help_text='URL 뒤에 붙일 내용 (예: #works)')
    order = models.IntegerField('순서', default=0)
    is_active = models.BooleanField('활성화', default=True)
    is_accent = models.BooleanField('강조색 (노란색)', default=False)
    new_tab = models.BooleanField('새 탭으로 열기', default=False)

    class Meta:
        verbose_name = '네비게이션 메뉴'
        verbose_name_plural = '네비게이션 메뉴'
        ordering = ['section', 'order', 'id']

    def __str__(self):
        return f'[{self.get_section_display()}] {self.emoji} {self.name}'


from django.db.models.signals import post_delete

def _clear_nav_cache(sender, **kwargs):
    from django.core.cache import cache
    cache.delete('nav_items_qs')

post_save.connect(_clear_nav_cache, sender=NavItem)
post_delete.connect(_clear_nav_cache, sender=NavItem)


class ProblemRoom(models.Model):
    team_name = models.CharField('팀명', max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'problem_room'
        verbose_name = '문제찾기 팀방'
        verbose_name_plural = '문제찾기 팀방'

    def __str__(self):
        return self.team_name


class ProblemMember(models.Model):
    room = models.ForeignKey(ProblemRoom, on_delete=models.CASCADE, related_name='members', verbose_name='팀방')
    name = models.CharField('이름', max_length=20)
    session_key = models.CharField('세션키', max_length=64, db_index=True)
    is_leader = models.BooleanField('조장', default=False)
    data = models.JSONField('선택 데이터', default=dict)
    last_seen = models.DateTimeField('최근 접속', auto_now=True)

    class Meta:
        db_table = 'problem_member'
        verbose_name = '문제찾기 팀원'
        verbose_name_plural = '문제찾기 팀원'
        unique_together = [('room', 'session_key')]

    def __str__(self):
        return f"{self.room.team_name} - {self.name}"


# ── 작품 평가단 ──────────────────────────────────────────────

def _gallery_upload_path(instance, filename):
    return f'gallery/{instance.room_id}/{filename}'


class GalleryRoom(models.Model):
    STATUS = [('waiting', '대기중'), ('voting', '투표중'), ('done', '완료')]
    name = models.CharField('방 이름', max_length=50)
    status = models.CharField('상태', max_length=10, choices=STATUS, default='waiting')
    current_index = models.IntegerField('현재 포스터 인덱스', default=-1)
    vote_duration = models.IntegerField('평가 시간(초)', default=0)  # 0=무제한
    poster_started_at = models.DateTimeField('포스터 시작 시각', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'gallery_room'
        verbose_name = '작품 평가단 방'
        verbose_name_plural = '작품 평가단 방'
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class GalleryPoster(models.Model):
    room = models.ForeignKey(GalleryRoom, on_delete=models.CASCADE, related_name='posters')
    image = models.ImageField('이미지', upload_to=_gallery_upload_path)
    title = models.CharField('제목', max_length=100, blank=True)
    order = models.PositiveIntegerField('순서', default=0)

    class Meta:
        db_table = 'gallery_poster'
        verbose_name = '포스터'
        verbose_name_plural = '포스터'
        ordering = ['order']

    def __str__(self):
        return f"{self.room.name} #{self.order}"


class GalleryCriteria(models.Model):
    room = models.ForeignKey(GalleryRoom, on_delete=models.CASCADE, related_name='criteria')
    name = models.CharField('항목명', max_length=50)
    description = models.CharField('설명', max_length=200, blank=True)
    max_score = models.PositiveIntegerField('배점', default=20)
    order = models.PositiveIntegerField('순서', default=0)

    class Meta:
        db_table = 'gallery_criteria'
        verbose_name = '평가항목'
        verbose_name_plural = '평가항목'
        ordering = ['order']

    def __str__(self):
        return f'{self.name} ({self.max_score}점)'


class GalleryMember(models.Model):
    room = models.ForeignKey(GalleryRoom, on_delete=models.CASCADE, related_name='members')
    name = models.CharField('이름', max_length=30)
    session_key = models.CharField('세션키', max_length=64)
    last_seen = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'gallery_member'
        verbose_name = '평가단 참여자'
        verbose_name_plural = '평가단 참여자'
        unique_together = [('room', 'session_key')]

    def __str__(self):
        return f"{self.room.name} - {self.name}"


class GalleryVote(models.Model):
    poster = models.ForeignKey(GalleryPoster, on_delete=models.CASCADE, related_name='votes')
    criteria = models.ForeignKey(GalleryCriteria, on_delete=models.CASCADE, null=True, blank=True, related_name='votes')
    voter_name = models.CharField('투표자 이름', max_length=30)
    voter_session = models.CharField('세션키', max_length=64)
    score = models.IntegerField('별점', default=5)  # 1~5
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'gallery_vote'
        verbose_name = '투표'
        verbose_name_plural = '투표'
        unique_together = [('poster', 'voter_session', 'criteria')]

    def __str__(self):
        return f"{self.poster} ← {self.voter_name}"


@receiver(post_delete, sender=GalleryRoom)
def _delete_gallery_room_files(sender, instance, **kwargs):
    folder = os.path.join(settings.MEDIA_ROOT, 'gallery', str(instance.id))
    if os.path.exists(folder):
        shutil.rmtree(folder)


class SatisfactionSurvey(models.Model):
    title = models.CharField('제목', max_length=200)
    slug = models.SlugField('슬러그', max_length=100, unique=True)
    is_active = models.BooleanField('활성', default=True)
    active_date = models.DateField('수업 날짜', null=True, blank=True)
    expected_count = models.IntegerField('예상 참여 인원', default=0)
    sessions_data = models.JSONField('차시 목록', default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'satisfaction_survey'
        verbose_name = '만족도 조사'
        verbose_name_plural = '만족도 조사'

    def __str__(self):
        return self.title


class SatisfactionResponse(models.Model):
    survey = models.ForeignKey(SatisfactionSurvey, on_delete=models.CASCADE, related_name='responses')
    respondent_name = models.CharField('이름', max_length=30)
    respondent_school = models.CharField('학교', max_length=50, blank=True)
    respondent_grade = models.CharField('학년', max_length=20, blank=True)
    motivations = models.JSONField('참여 동기', default=list)
    session_key = models.CharField('세션키', max_length=100)
    overall_score = models.IntegerField('전체 만족도')
    session_scores = models.JSONField('차시별 만족도', default=dict)
    favorite_sessions = models.JSONField('재미있었던 차시', default=list)
    hardest_sessions = models.JSONField('어려웠던 차시', default=list)
    attend_again = models.CharField('재참여 의향', max_length=60, blank=True)
    recommend = models.CharField('추천 의향', max_length=60, blank=True)
    ai_interests = models.JSONField('배우고 싶은 AI 분야', default=list)
    good_points = models.TextField('좋았던 점', blank=True)
    bad_points = models.TextField('아쉬웠던 점', blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'satisfaction_response'
        verbose_name = '만족도 응답'
        verbose_name_plural = '만족도 응답'
        unique_together = [('survey', 'session_key')]

    def __str__(self):
        return f"{self.survey.title} - {self.respondent_name}"


class ExamRegistration(models.Model):
    EVENT_TYPE_CHOICES = [
        ('cert', '자격시험'),
        ('contest', '대회'),
    ]
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='exam_registrations',
        verbose_name='회원',
    )
    event_type = models.CharField('종류', max_length=10, choices=EVENT_TYPE_CHOICES, default='cert')
    event_name = models.CharField('대회/자격시험명', max_length=200)
    competition_type = models.ForeignKey(
        'CompetitionType',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        verbose_name='대회종류 (연결)',
    )
    cert_info = models.ForeignKey(
        'CertInfo',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        verbose_name='자격종류 (연결)',
    )
    exam_date = models.DateField('시험/대회 날짜')
    exam_time = models.TimeField('시간', null=True, blank=True)
    note = models.TextField('메모', blank=True)
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='registered_exams',
        verbose_name='등록 관리자',
    )
    created_at = models.DateTimeField('등록일시', auto_now_add=True)

    class Meta:
        verbose_name = '대회/자격 접수 이력'
        verbose_name_plural = '대회/자격 접수 이력'
        ordering = ['exam_date', 'exam_time', '-created_at']

    def __str__(self):
        return f"{self.user.username} - {self.event_name} ({self.exam_date})"


class InstagramConfig(models.Model):
    """인스타그램 그래프 API 연동 설정 (싱글턴, pk=1 고정 사용)"""
    access_token = models.TextField('액세스 토큰', blank=True, default='')
    ig_user_id = models.CharField('인스타그램 비즈니스 계정 ID', max_length=50, blank=True, default='')
    app_id = models.CharField('Meta 앱 ID', max_length=50, blank=True, default='')
    app_secret = models.CharField('Meta 앱 시크릿', max_length=100, blank=True, default='')
    token_expires_at = models.DateTimeField('토큰 만료 예정일시', null=True, blank=True)
    last_synced_at = models.DateTimeField('마지막 동기화 시각', null=True, blank=True)
    last_attempted_at = models.DateTimeField('마지막 동기화 시도 시각(성공/실패 무관)', null=True, blank=True)
    last_sync_error = models.CharField('마지막 동기화 오류', max_length=300, blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '인스타그램 연동 설정'
        verbose_name_plural = '인스타그램 연동 설정'

    def __str__(self):
        return '인스타그램 연동 설정'


class InstagramPost(models.Model):
    """동기화해 온 인스타그램 게시물 캐시"""
    media_id = models.CharField('미디어 ID', max_length=64, unique=True)
    media_type = models.CharField('미디어 유형', max_length=20, blank=True, default='')
    media_url = models.URLField('미디어 URL', max_length=500, blank=True, default='')
    thumbnail_url = models.URLField('썸네일 URL(동영상용)', max_length=500, blank=True, default='')
    permalink = models.URLField('인스타그램 링크', max_length=500, blank=True, default='')
    caption = models.TextField('캡션', blank=True, default='')
    carousel_children = models.JSONField('여러 장(캐러셀) 하위 미디어 목록', blank=True, null=True,
        help_text='[{"media_type":"IMAGE","media_url":"...","thumbnail_url":"..."}, ...]')
    manual_category = models.CharField('수동 지정 필터 카테고리', max_length=20, blank=True, default='',
        help_text='관리자가 직접 배정한 카테고리 코드. 비어 있으면 캡션 키워드로 자동 분류됨.')
    is_excluded = models.BooleanField('갤러리에서 제외', default=False,
        help_text='인스타그램 프로필 상단 고정 게시물 등, 학원 갤러리에는 노출하지 않을 게시물')
    posted_at = models.DateTimeField('게시일시', null=True, blank=True)
    like_count = models.PositiveIntegerField('좋아요 수', default=0)
    comments_count = models.PositiveIntegerField('댓글 수', default=0)
    synced_at = models.DateTimeField('동기화 시각', auto_now=True)

    class Meta:
        ordering = ['-posted_at']
        verbose_name = '인스타그램 게시물'
        verbose_name_plural = '인스타그램 게시물'

    def __str__(self):
        return f'{self.media_id} ({self.posted_at})'


class YoutubeVideo(models.Model):
    """동기화해 온 메듀랩 유튜브 채널 영상 목록"""
    video_id = models.CharField('영상 ID', max_length=20, unique=True)
    title = models.CharField('제목', max_length=200, blank=True, default='')
    is_short = models.BooleanField('쇼츠', default=False)
    published_at = models.DateTimeField('게시일시', null=True, blank=True)
    sort_order = models.IntegerField('순서(클수록 최신)', default=0)
    is_excluded = models.BooleanField('목록에서 제외', default=False)
    synced_at = models.DateTimeField('동기화 시각', auto_now=True)

    class Meta:
        ordering = ['-sort_order', '-published_at', '-id']
        verbose_name = '유튜브 영상'
        verbose_name_plural = '유튜브 영상'

    def __str__(self):
        return self.title or self.video_id


class YoutubeSyncState(models.Model):
    """유튜브 동기화 상태 (싱글턴, pk=1)"""
    last_attempted_at = models.DateTimeField('마지막 동기화 시도 시각', null=True, blank=True)
    last_synced_at = models.DateTimeField('마지막 동기화 시각', null=True, blank=True)
    last_sync_error = models.CharField('마지막 동기화 오류', max_length=300, blank=True, default='')

    class Meta:
        verbose_name = '유튜브 동기화 상태'
        verbose_name_plural = '유튜브 동기화 상태'


def _instagram_upload_original_path(instance, filename):
    return f'instagram_uploads/originals/{instance.draft_id}/{filename}'


def _instagram_upload_final_path(instance, filename):
    return f'instagram_uploads/final/{instance.draft_id}/{filename}'


class InstagramUploadDraft(models.Model):
    """AI 인스타 업로드 - 분석/변환 결과를 게시 전 검토하기 위한 임시 초안"""
    STATUS_DRAFT = 'draft'
    STATUS_SCHEDULED = 'scheduled'
    STATUS_PUBLISHING = 'publishing'
    STATUS_PUBLISHED = 'published'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [
        (STATUS_DRAFT, '검토중'),
        (STATUS_SCHEDULED, '예약됨'),
        (STATUS_PUBLISHING, '게시중'),
        (STATUS_PUBLISHED, '게시완료'),
        (STATUS_FAILED, '실패'),
    ]

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='instagram_upload_drafts')
    caption_draft = models.TextField('AI 생성 캡션(수정 가능)', blank=True)
    user_context = models.TextField('업로드 시 참고 내용', blank=True)
    status = models.CharField('상태', max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    scheduled_at = models.DateTimeField('예약 게시 시각', null=True, blank=True)
    published_media_id = models.CharField('게시된 인스타그램 미디어 ID', max_length=64, blank=True, default='')
    published_permalink = models.URLField('게시된 인스타그램 링크', max_length=500, blank=True, default='')
    error_message = models.CharField('실패 사유', max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = '인스타 AI 업로드 초안'
        verbose_name_plural = '인스타 AI 업로드 초안'

    def __str__(self):
        return f'초안 #{self.pk} ({self.get_status_display()})'


class InstagramUploadDraftItem(models.Model):
    MEDIA_IMAGE = 'IMAGE'
    MEDIA_VIDEO = 'VIDEO'
    MEDIA_TYPE_CHOICES = [
        (MEDIA_IMAGE, '이미지'),
        (MEDIA_VIDEO, '영상'),
    ]

    draft = models.ForeignKey(InstagramUploadDraft, on_delete=models.CASCADE, related_name='items')
    order = models.PositiveIntegerField('순서', default=0)
    media_type = models.CharField('미디어 유형', max_length=10, choices=MEDIA_TYPE_CHOICES)
    original_file = models.FileField('원본 파일', upload_to=_instagram_upload_original_path)
    final_file = models.FileField('게시용 파일', upload_to=_instagram_upload_final_path, blank=True)
    has_face = models.BooleanField('얼굴 감지됨', default=False)
    ai_description = models.TextField('AI 분석 설명', blank=True)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = '인스타 AI 업로드 초안 항목'
        verbose_name_plural = '인스타 AI 업로드 초안 항목'

    def __str__(self):
        return f'{self.draft_id}번 초안 - {self.order}번 항목'


class FutureCareerSave(models.Model):
    """AI 미래직업영상 Web Activity 진행 상황 저장 (로그인 없이 이름+학년 기반으로 저장/불러오기)"""
    name = models.CharField('이름', max_length=50)
    birthdate = models.CharField('생년월일', max_length=10, blank=True, default='')
    data = models.JSONField('진행 데이터(lesson1Data~lesson12Data)', default=dict, blank=True)
    updated_at = models.DateTimeField('마지막 저장 시각', auto_now=True)

    class Meta:
        verbose_name = '미래직업영상 저장'
        verbose_name_plural = '미래직업영상 저장'
        unique_together = ('name', 'birthdate')

    def __str__(self):
        return f'{self.name}({self.birthdate}) ({self.updated_at:%Y-%m-%d %H:%M})'


class ContentFinderDraft(models.Model):
    """나만의 콘텐츠 주제 찾기 - 회원 임시저장 (계정당 1개)"""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='content_finder_draft')
    data = models.JSONField('임시저장 데이터', default=dict, blank=True)
    updated_at = models.DateTimeField('마지막 저장 시각', auto_now=True)

    class Meta:
        verbose_name = '콘텐츠 주제 찾기 임시저장'
        verbose_name_plural = '콘텐츠 주제 찾기 임시저장'

    def __str__(self):
        return f'{self.user.username} 콘텐츠 주제 찾기 초안'


class ContentIdeaFinderDraft(models.Model):
    """나만의 콘텐츠 아이디어 찾기 - 회원 임시저장 (계정당 1개)"""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='content_idea_finder_draft')
    data = models.JSONField('임시저장 데이터', default=dict, blank=True)
    updated_at = models.DateTimeField('마지막 저장 시각', auto_now=True)

    class Meta:
        verbose_name = '콘텐츠 아이디어 찾기 임시저장'
        verbose_name_plural = '콘텐츠 아이디어 찾기 임시저장'

    def __str__(self):
        return f'{self.user.username} 콘텐츠 아이디어 찾기 초안'


class ContentPlanDraft(models.Model):
    """콘텐츠 기획안 - 회원 임시저장 (계정당 1개)"""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='content_plan_draft')
    data = models.JSONField('임시저장 데이터', default=dict, blank=True)
    updated_at = models.DateTimeField('마지막 저장 시각', auto_now=True)

    class Meta:
        verbose_name = '콘텐츠 기획안 임시저장'
        verbose_name_plural = '콘텐츠 기획안 임시저장'

    def __str__(self):
        return f'{self.user.username} 콘텐츠 기획안 초안'


class ChannelBrandingDraft(models.Model):
    """유튜브 채널 만들기(로고/배너) - 회원 임시저장 (계정당 1개)"""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='channel_branding_draft')
    data = models.JSONField('임시저장 데이터', default=dict, blank=True)
    updated_at = models.DateTimeField('마지막 저장 시각', auto_now=True)

    class Meta:
        verbose_name = '유튜브 채널 만들기 임시저장'
        verbose_name_plural = '유튜브 채널 만들기 임시저장'

    def __str__(self):
        return f'{self.user.username} 유튜브 채널 만들기 초안'


class ContentFinderSubmission(models.Model):
    """AI 프롬프트 생성기 - 나만의 콘텐츠 찾기 실습 활동 제출 (로그인 불필요)"""
    name = models.CharField('이름', max_length=50)
    known_items = models.JSONField('내가 잘 아는 것 3가지', default=list, blank=True)
    liked_items = models.JSONField('내가 좋아하는 것 3가지', default=list, blank=True)
    content_idea = models.TextField('콘텐츠 아이디어', blank=True, default='')
    poster_image = models.ImageField('포스터 이미지', upload_to='content_finder/posters/%Y/%m/', blank=True, null=True)
    created_at = models.DateTimeField('제출 시각', auto_now_add=True)

    class Meta:
        verbose_name = '나만의 콘텐츠 찾기 제출'
        verbose_name_plural = '나만의 콘텐츠 찾기 제출'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.created_at:%Y-%m-%d %H:%M})'


class AIToolAccess(models.Model):
    """AI활용 클래스(/tools/ai-prompts/) 도구 카드별 공개 설정. 행이 없으면 '공개'."""
    PUBLIC = 'public'
    MEMBER = 'member'
    TEACHER = 'teacher'
    MEDULAB = 'medulab'
    STAFF = 'staff'
    PRIVATE = 'private'
    MODE_CHOICES = [
        (PUBLIC, '전체공개'),
        (MEMBER, '회원공개'),
        (TEACHER, '강사공개'),
        (MEDULAB, '메듀랩 공개'),
        (STAFF, '스텝공개'),
        (PRIVATE, '비공개'),
    ]
    key = models.CharField('카드 키', max_length=60, unique=True)
    mode = models.CharField('공개 설정', max_length=10, choices=MODE_CHOICES, default=PUBLIC)

    class Meta:
        verbose_name = 'AI 도구 공개 설정'
        verbose_name_plural = 'AI 도구 공개 설정'

    def __str__(self):
        return f'{self.key}: {self.get_mode_display()}'


class AIPromptCardOrder(models.Model):
    """AI 프롬프트 생성기 허브 페이지의 카드 노출 순서 (관리자 드래그앤드롭으로 설정, 싱글턴)"""
    order = models.JSONField('카드 순서(키 목록)', default=list, blank=True)
    program_order = models.JSONField('20선 프로그램 순서(번호 목록)', default=list, blank=True)
    updated_at = models.DateTimeField('마지막 수정 시각', auto_now=True)

    class Meta:
        verbose_name = 'AI 프롬프트 카드 순서'
        verbose_name_plural = 'AI 프롬프트 카드 순서'

    def __str__(self):
        return f'카드 순서 ({self.updated_at:%Y-%m-%d %H:%M})'


class MugCupSubmission(models.Model):
    """AI 활용 머그컵 만들기 - 학생 결과물 제출 (로그인 불필요)"""
    name = models.CharField('이름', max_length=50)
    birthdate = models.CharField('생년월일', max_length=10, blank=True, default='')
    audience = models.CharField('대상', max_length=20, blank=True, default='')
    subject = models.TextField('내용(프롬프트 주제)', blank=True, default='')
    image = models.ImageField('결과물 이미지', upload_to='mug_cup/submissions/%Y/%m/', blank=True, null=True)
    created_at = models.DateTimeField('제출 시각', auto_now_add=True)

    class Meta:
        verbose_name = '머그컵 만들기 결과물 제출'
        verbose_name_plural = '머그컵 만들기 결과물 제출'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.created_at:%Y-%m-%d %H:%M})'


class ContentIdeaThumbnailSubmission(models.Model):
    """AI 프롬프트 생성기 - 나만의 콘텐츠 아이디어 찾기 썸네일 제출 (로그인 불필요)"""
    name = models.CharField('이름', max_length=50)
    topic = models.CharField('콘텐츠 주제', max_length=200, blank=True, default='')
    channel = models.CharField('채널명', max_length=100, blank=True, default='')
    chosen_idea = models.TextField('선택한 아이디어', blank=True, default='')
    chosen_title = models.CharField('선택한 제목', max_length=200, blank=True, default='')
    thumbnail_image = models.ImageField('썸네일 이미지', upload_to='content_idea/thumbnails/%Y/%m/', blank=True, null=True)
    created_at = models.DateTimeField('제출 시각', auto_now_add=True)

    class Meta:
        verbose_name = '콘텐츠 아이디어 썸네일 제출'
        verbose_name_plural = '콘텐츠 아이디어 썸네일 제출'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.created_at:%Y-%m-%d %H:%M})'


# ----------------------------------------------------------------------
# 특강 프로그램 (모집 · 예약 신청 · 결제)
# ----------------------------------------------------------------------
class SpecialLecture(models.Model):
    """특강 프로그램(모집 공고). 관리자가 등록하고 학부모/비회원이 예약 신청한다"""

    title = models.CharField('특강명', max_length=120)
    summary = models.CharField('한 줄 소개', max_length=200, blank=True)
    description = models.TextField('상세 안내', blank=True,
                                   help_text='일시·장소·정원·참가비는 위쪽에 자동으로 표시돼요. 여기에는 준비물, 대상, 진행 내용 등을 적어 주세요.')
    lecture_at = models.DateTimeField('특강 시작 일시')
    end_time = models.TimeField('종료 시각', null=True, blank=True, help_text='예: 14:30 (비워 두면 시작 시각만 표시)')
    location = models.CharField('장소', max_length=200, blank=True)
    capacity = models.PositiveIntegerField('모집 정원', default=0, help_text='0이면 인원 제한 없음')
    base_price = models.PositiveIntegerField('기본 참가비(원)', default=20000)
    friend_discount = models.PositiveIntegerField('친구 할인(원)', default=10000,
                                                  help_text='메듀랩에 다니는 친구를 적거나 친구와 함께 신청할 때 1인당 할인 금액')
    registration_open = models.BooleanField('예약 신청 받기', default=True)
    is_active = models.BooleanField('목록에 노출', default=True)
    poster = models.ImageField('썸네일 이미지', upload_to='special_lectures/', blank=True, null=True,
                               help_text='목록과 상세 화면 위쪽에 보여요. 없으면 아래 이모지로 대신해요.')
    thumb_emoji = models.CharField('썸네일 이모지', max_length=8, default='🎤', blank=True,
                                   help_text='이미지가 없을 때 썸네일에 크게 보여 줄 이모지 (예: ☕ 🤖 🎨)')
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    PENDING_HOLD_MINUTES = 30   # 결제 대기 중인 신청이 자리를 잡고 있는 시간

    class Meta:
        verbose_name = '특강 프로그램'
        verbose_name_plural = '특강 프로그램'
        ordering = ['-lecture_at']

    def __str__(self):
        return self.title

    @property
    def location_short(self):
        """목록 카드용 장소: 괄호 안의 주소는 빼고 장소 이름만 보여 준다"""
        return (self.location or '').split('(')[0].strip()

    def seats_taken(self):
        """확정된 참가자 + 결제 대기 중(30분 이내)인 참가자 수"""
        hold_from = timezone.now() - timedelta(minutes=self.PENDING_HOLD_MINUTES)
        return SpecialLectureParticipant.objects.filter(
            reservation__lecture=self,
        ).filter(
            models.Q(reservation__status=SpecialLectureReservation.STATUS_CONFIRMED)
            | models.Q(reservation__status=SpecialLectureReservation.STATUS_PENDING, reservation__created_at__gte=hold_from)
        ).count()

    def waitlist_count(self):
        return self.reservations.filter(status=SpecialLectureReservation.STATUS_WAITLIST).count()

    def seats_left(self):
        """남은 자리 수. 정원 제한이 없으면 None"""
        if not self.capacity:
            return None
        return max(self.capacity - self.seats_taken(), 0)

    @property
    def is_full(self):
        left = self.seats_left()
        return left is not None and left <= 0

    @property
    def accepts_applications(self):
        """신청(정원이 찼으면 대기 신청)을 받을 수 있는 상태인지"""
        return self.is_active and self.registration_open and self.lecture_at >= timezone.now()

    @property
    def is_open(self):
        return self.accepts_applications and not self.is_full


class SpecialLectureImage(models.Model):
    """수업 내용에 보여 줄 예시 사진"""

    lecture = models.ForeignKey(SpecialLecture, on_delete=models.CASCADE, related_name='images', verbose_name='특강')
    image = models.ImageField('예시 사진', upload_to='special_lectures/examples/')
    order = models.PositiveIntegerField('순서', default=0)
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    class Meta:
        verbose_name = '특강 예시 사진'
        verbose_name_plural = '특강 예시 사진'
        ordering = ['order', 'id']

    def __str__(self):
        return f'{self.lecture.title} 예시 사진'


class SpecialLectureReservation(models.Model):
    """특강 예약 신청 한 건 (신청자 1명 + 참가자 여러 명)"""

    STATUS_PENDING = 'pending'
    STATUS_CONFIRMED = 'confirmed'
    STATUS_CANCELED = 'canceled'
    STATUS_WAITLIST = 'waitlist'
    STATUS_CHOICES = [
        (STATUS_PENDING, '결제 대기'),
        (STATUS_CONFIRMED, '예약 확정'),
        (STATUS_CANCELED, '취소'),
        (STATUS_WAITLIST, '대기 신청'),
    ]

    lecture = models.ForeignKey(SpecialLecture, on_delete=models.CASCADE, related_name='reservations', verbose_name='특강')
    applicant = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='special_reservations', verbose_name='신청 회원')
    applicant_name = models.CharField('신청자 이름', max_length=50)
    phone = models.CharField('연락처', max_length=20)
    email = models.CharField('이메일', max_length=100, blank=True)
    referral_friend = models.CharField('메듀랩 다니는 친구', max_length=50, blank=True,
                                       help_text='친구 할인 근거로 신청자가 적은 메듀랩 재원생 친구 이름 (관리자 확인용)')
    status = models.CharField('상태', max_length=12, choices=STATUS_CHOICES, default=STATUS_PENDING)
    amount = models.PositiveIntegerField('결제 금액(원)', default=0)
    discount = models.PositiveIntegerField('할인 합계(원)', default=0)
    token = models.CharField('조회 토큰', max_length=64, unique=True, blank=True)
    portone_payment_id = models.CharField('포트원 결제건 ID', max_length=100, unique=True, blank=True)
    portone_pay_method = models.CharField('결제 수단', max_length=30, blank=True)
    paid_at = models.DateTimeField('결제일시', null=True, blank=True)
    privacy_agreed_at = models.DateTimeField('개인정보 수집·이용 동의 일시', null=True, blank=True)
    refunded_at = models.DateTimeField('환불 완료일시', null=True, blank=True)
    refund_detail = models.CharField('환불 결과', max_length=300, blank=True)
    reminder_sent_at = models.DateTimeField('하루 전 안내 발송일시', null=True, blank=True)
    notified_at = models.DateTimeField('알림톡 발송일시', null=True, blank=True)
    notify_detail = models.CharField('알림톡 발송 결과', max_length=300, blank=True)
    memo = models.CharField('관리자 메모', max_length=200, blank=True)
    created_at = models.DateTimeField('신청일시', auto_now_add=True)

    class Meta:
        verbose_name = '특강 예약'
        verbose_name_plural = '특강 예약'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.lecture.title} - {self.applicant_name}'

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = secrets.token_urlsafe(24)
        if not self.portone_payment_id:
            self.portone_payment_id = f'special-{uuid.uuid4().hex}'
        super().save(*args, **kwargs)

    @property
    def is_expired_pending(self):
        return (self.status == self.STATUS_PENDING
                and self.created_at < timezone.now() - timedelta(minutes=SpecialLecture.PENDING_HOLD_MINUTES))


class SpecialLectureParticipant(models.Model):
    """예약에 포함된 참가자(학생) 한 명"""

    reservation = models.ForeignKey(SpecialLectureReservation, on_delete=models.CASCADE,
                                    related_name='participants', verbose_name='예약')
    name = models.CharField('참가자 이름', max_length=50)
    school = models.CharField('학교', max_length=50, blank=True)
    grade = models.CharField('학년', max_length=50, blank=True)
    birth_date = models.DateField('생년월일', null=True, blank=True)
    student = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='special_participations', verbose_name='연결된 학생 계정')
    is_friend = models.BooleanField('친구 참가', default=False)
    price = models.PositiveIntegerField('참가비(원)', default=0)
    note = models.CharField('적용 내역', max_length=50, blank=True)

    class Meta:
        verbose_name = '특강 참가자'
        verbose_name_plural = '특강 참가자'
        ordering = ['id']

    def __str__(self):
        return self.name


class SpecialLectureCoupon(models.Model):
    """특강 1회 무료 참여 쿠폰 (회원가입 시 1장 지급)"""

    KIND_WELCOME = 'welcome'

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='special_coupons', verbose_name='회원')
    kind = models.CharField('종류', max_length=20, default=KIND_WELCOME)
    created_at = models.DateTimeField('지급일', auto_now_add=True)
    used_at = models.DateTimeField('사용일시', null=True, blank=True)
    reservation = models.ForeignKey(SpecialLectureReservation, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='coupons', verbose_name='사용한 예약')

    class Meta:
        verbose_name = '특강 무료 쿠폰'
        verbose_name_plural = '특강 무료 쿠폰'
        ordering = ['created_at']

    def __str__(self):
        return f'{self.user.username} 특강 무료 쿠폰'


class MeduCodeProject(models.Model):
    """메듀코드에서 회원이 계정에 저장한 작품 (프로젝트 JSON 통째로)."""
    MAX_BYTES = 2 * 1024 * 1024   # 작품 1개 상한
    MAX_PER_USER = 30             # 회원당 작품 수 상한

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='meducode_projects', verbose_name='회원')
    name = models.CharField('작품 이름', max_length=100)
    data = models.TextField('작품 데이터')
    size = models.PositiveIntegerField('크기(바이트)', default=0)
    created_at = models.DateTimeField('만든 날', auto_now_add=True)
    updated_at = models.DateTimeField('수정한 날', auto_now=True)

    class Meta:
        verbose_name = '메듀코드 작품'
        verbose_name_plural = '메듀코드 작품'
        ordering = ['-updated_at']

    def __str__(self):
        return f'{self.user.username} - {self.name}'


class MeduCodeTtsUsage(models.Model):
    """메듀코드 TTS 로 하루에 만든 글자 수 (회원별). 비용이 드는 서비스라 한도를 확인하는 데 쓴다."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='meducode_tts_usage', verbose_name='회원')
    date = models.DateField('날짜')
    chars = models.PositiveIntegerField('글자 수', default=0)

    class Meta:
        verbose_name = '메듀코드 음성 사용량'
        verbose_name_plural = '메듀코드 음성 사용량'
        constraints = [models.UniqueConstraint(fields=['user', 'date'], name='meducode_tts_usage_per_day')]

    def __str__(self):
        return f'{self.user.username} {self.date} {self.chars}자'


class MeduCodeSetting(models.Model):
    """메듀코드 [설정] 창에서 관리자가 정한 값 (한 줄만 씀, pk=1). 비어 있는 값은 settings.py 의 값을 쓴다."""
    tts_key_encrypted = models.TextField('TTS API 키(암호화)', blank=True, default='')
    tts_user_daily_chars = models.PositiveIntegerField('회원별 하루 글자 수', null=True, blank=True)
    tts_monthly_chars = models.PositiveIntegerField('월 전체 글자 수', null=True, blank=True)
    updated_at = models.DateTimeField('수정한 날', auto_now=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='수정한 사람')

    class Meta:
        verbose_name = '메듀코드 설정'
        verbose_name_plural = '메듀코드 설정'

    def __str__(self):
        return '메듀코드 설정'


class AdminMessage(models.Model):
    """관리자가 학부모·회원에게 보내는 안내 문구 모음 (가입 안내 등). 관리 화면에서 복사해 바로 붙여 넣어 쓴다."""
    title = models.CharField('제목', max_length=100)
    body = models.TextField('내용')
    display_order = models.PositiveIntegerField('표시 순서', default=0)
    created_at = models.DateTimeField('만든 날', auto_now_add=True)
    updated_at = models.DateTimeField('수정한 날', auto_now=True)

    class Meta:
        verbose_name = '안내 메시지'
        verbose_name_plural = '안내 메시지'
        ordering = ['display_order', 'id']

    def __str__(self):
        return self.title


class AdminNotification(models.Model):
    """관리자 종 버튼에 보이는 알림. 관리자 모두가 같은 목록과 읽음 상태를 본다."""
    kind = models.CharField('종류', max_length=20, default='info')
    title = models.CharField('제목', max_length=150)
    body = models.CharField('내용', max_length=300, blank=True)
    url = models.CharField('이동 주소', max_length=300, blank=True)
    is_read = models.BooleanField('읽음', default=False)
    created_at = models.DateTimeField('발생 시각', auto_now_add=True)

    class Meta:
        verbose_name = '관리자 알림'
        verbose_name_plural = '관리자 알림'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return self.title


# ── AI활용 교과연계탐구 (수업 입장 학생) ──────────────────────

def inquiry_storage():
    """학생 이미지는 공개 media 밖에 두고, 권한을 확인하는 뷰로만 내보낸다."""
    return FileSystemStorage(location=settings.INQUIRY_MEDIA_DIR)


def _inquiry_image_path(instance, filename):
    return f'{instance.student.course_id}/{instance.student_id}/{uuid.uuid4().hex}.jpg'


class InquiryCourse(models.Model):
    """수업 한 개 = 학교(수업 이름)의 한 반."""
    title = models.CharField('수업 이름', max_length=60)
    grade = models.CharField('학년', max_length=4, blank=True)
    class_no = models.PositiveSmallIntegerField('반', default=0)
    instructors = models.ManyToManyField(User, blank=True, related_name='inquiry_courses', verbose_name='배정 강사')
    is_open = models.BooleanField('학생 입장 허용', default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = '교과연계탐구 수업'
        verbose_name_plural = '교과연계탐구 수업'
        ordering = ['title', 'grade', 'class_no']

    @property
    def label(self):
        if not self.grade:
            return f'{self.title} (학년·반 미설정)'
        return f'{self.title} {self.grade} {self.class_no}반'

    def __str__(self):
        return self.label


class InquiryExternalTeacher(models.Model):
    """계정 없는 외부 강사. 이름과 비밀번호로 들어와 배치된 반만 본다."""
    name = models.CharField('이름', max_length=20, unique=True)
    password = models.CharField('비밀번호(해시)', max_length=128)
    courses = models.ManyToManyField(InquiryCourse, blank=True, related_name='external_teachers')
    fail_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = '교과연계탐구 외부강사'
        verbose_name_plural = '교과연계탐구 외부강사'
        ordering = ['name']

    def __str__(self):
        return self.name


class InquiryStudent(models.Model):
    course = models.ForeignKey(InquiryCourse, on_delete=models.CASCADE, related_name='students')
    grade = models.CharField('학년', max_length=4)
    class_no = models.PositiveSmallIntegerField('반')
    number = models.PositiveSmallIntegerField('번호')
    name = models.CharField('이름', max_length=20)
    pin_salt = models.CharField(max_length=32, blank=True)
    pin_hash = models.CharField(max_length=64, blank=True)   # 비어 있으면 다음 입장 때 새로 정한다
    pin_fail_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    data = models.JSONField('작성 내용', default=dict, blank=True)
    rev = models.PositiveIntegerField(default=0)
    step = models.PositiveSmallIntegerField('활동지 단계', default=1)
    sheet_filled = models.PositiveSmallIntegerField('활동지 작성 칸', default=0)
    report_filled = models.PositiveSmallIntegerField('보고서 작성 칸', default=0)
    last_seen = models.DateTimeField('최근 접속', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = '교과연계탐구 학생'
        verbose_name_plural = '교과연계탐구 학생'
        ordering = ['grade', 'class_no', 'number']
        unique_together = [('course', 'grade', 'class_no', 'number')]

    def __str__(self):
        return f'{self.grade} {self.class_no}반 {self.number}번 {self.name}'


class InquiryImage(models.Model):
    KIND_CHOICES = [('slide', '발표 슬라이드'), ('result', '탐구결과')]

    student = models.ForeignKey(InquiryStudent, on_delete=models.CASCADE, related_name='images')
    kind = models.CharField(max_length=6, choices=KIND_CHOICES)
    slot = models.PositiveSmallIntegerField()
    image = models.FileField(storage=inquiry_storage, upload_to=_inquiry_image_path)
    uploaded_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['kind', 'slot']
        unique_together = [('student', 'kind', 'slot')]


@receiver(post_delete, sender=InquiryImage)
def _delete_inquiry_image_file(sender, instance, **kwargs):
    instance.image.delete(save=False)


class LessonShortcut(models.Model):
    """수업이 있는 날 첫 화면에 보여 주는 '바로가기'. 관리자가 날짜와 이동할 페이지를 정한다."""

    title = models.CharField('제목', max_length=60, help_text='예: AI활용 교과연계탐구')
    note = models.CharField('부제목', max_length=100, blank=True, help_text='예: 금호중앙중 1학년')
    url = models.CharField('이동할 페이지', max_length=300)
    start_date = models.DateField('보여 줄 날짜(시작)')
    end_date = models.DateField('보여 줄 날짜(끝)', null=True, blank=True, help_text='비우면 시작 날짜 하루만 보여요')
    dates = models.CharField('보여 줄 날짜(골라서)', max_length=1000, blank=True,
                             help_text='14일, 18일처럼 날짜를 골라 정하면 ,2026-12-14,2026-12-18, 형태로 저장돼요. 비면 시작~끝 기간을 써요')
    is_active = models.BooleanField('사용', default=True)
    created_at = models.DateTimeField('등록일', auto_now_add=True)

    class Meta:
        verbose_name = '수업 바로가기'
        verbose_name_plural = '수업 바로가기'
        ordering = ['start_date', 'id']

    def __str__(self):
        return self.title

    @property
    def date_list(self):
        return sorted(d for d in self.dates.split(',') if d)

    @property
    def last_date(self):
        return self.end_date or self.start_date

    @classmethod
    def active_on(cls, day):
        from django.db.models import Q
        iso = day.isoformat()
        picked = Q(dates__contains=f',{iso},')
        ranged = Q(dates='') & Q(start_date__lte=day) & (Q(end_date__gte=day) | Q(end_date__isnull=True, start_date=day))
        return cls.objects.filter(is_active=True).filter(picked | ranged)

class ExhibitionAvatar(models.Model):
    """전시관에서 쓰는 가입회원의 캐릭터."""
    user = models.OneToOneField('auth.User', on_delete=models.CASCADE, related_name='exhibition_avatar')
    nickname = models.CharField('별명', max_length=12)
    body_color = models.CharField('몸 색', max_length=7, default='#6D4BE0')
    hat = models.CharField('모자', max_length=12, default='none')
    face = models.CharField('얼굴', max_length=8, default='😀')
    skin = models.CharField('피부색', max_length=7, default='#ffdcc0')
    hair = models.CharField('머리 모양', max_length=12, default='short')
    hair_color = models.CharField('머리 색', max_length=7, default='#2b1b12')
    top = models.CharField('상의', max_length=12, default='tshirt')
    bottom = models.CharField('하의', max_length=12, default='pants')
    bottom_color = models.CharField('하의 색', max_length=7, default='#334155')
    outfit = models.CharField('세트 의상', max_length=12, default='none')
    acc = models.CharField('악세사리', max_length=12, default='none')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '전시관 캐릭터'
        verbose_name_plural = '전시관 캐릭터'

    def __str__(self):
        return f'{self.nickname} ({self.user})'


class WishMessage(models.Model):
    """전시관 '소원·응원 벽'에 붙는 쪽지."""
    user = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='wish_messages')
    nickname = models.CharField('별명', max_length=12)
    text = models.CharField('내용', max_length=60)
    color = models.CharField('쪽지 색', max_length=7, default='#fde68a')
    is_visible = models.BooleanField('보이기', default=True)
    is_pending = models.BooleanField('승인 대기', default=False)
    created_at = models.DateTimeField('작성일', auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = '소원·응원 쪽지'
        verbose_name_plural = '소원·응원 쪽지'

    def __str__(self):
        return f'{self.nickname}: {self.text[:20]}'

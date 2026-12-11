"""
메듀랩 AI로봇코딩 융합학원 - Student Arcade
Django Settings
"""
import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

# SECURITY WARNING: 배포 시 반드시 변경하세요!
SECRET_KEY = 'django-insecure-change-this-in-production-medulab-2026'

ANTHROPIC_API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')

# 캠프 로그인 도우미 인증메일함 (Microsoft Graph, 앱 전용 읽기). 비면 모달이 'Outlook에서 열기'만 안내한다.
MS_MAIL_TENANT_ID = os.environ.get('MS_MAIL_TENANT_ID', '')
MS_MAIL_CLIENT_ID = os.environ.get('MS_MAIL_CLIENT_ID', '')
MS_MAIL_CLIENT_SECRET = os.environ.get('MS_MAIL_CLIENT_SECRET', '')
MS_MAIL_MAILBOX = os.environ.get('MS_MAIL_MAILBOX', 'admin@makinglab.onmicrosoft.com')

# 상담 문의 / 사업자 정보 (.env에서 재정의)
ACADEMY_PHONE = os.environ.get('ACADEMY_PHONE', '')
ACADEMY_PHONE_MOBILE = os.environ.get('ACADEMY_PHONE_MOBILE', '')
ACADEMY_KAKAO_CHANNEL_URL = os.environ.get('ACADEMY_KAKAO_CHANNEL_URL', '')
ACADEMY_CEO_NAME = os.environ.get('ACADEMY_CEO_NAME', '')
ACADEMY_BIZ_NUMBER = os.environ.get('ACADEMY_BIZ_NUMBER', '')
ACADEMY_ADDRESS = os.environ.get('ACADEMY_ADDRESS', '')
SITE_BASE_URL = os.environ.get('SITE_BASE_URL', 'https://medulab.kr')

# 카카오 (소셜 로그인 + '나에게 보내기' 상담 알림 겸용 앱 키)
KAKAO_CLIENT_ID = os.environ.get('KAKAO_CLIENT_ID', '')
KAKAO_CLIENT_SECRET = os.environ.get('KAKAO_CLIENT_SECRET', '')

# 학부모 카카오 알림톡 (솔라피). 키/채널/템플릿이 모두 설정되어야 실제 발송하고,
# 하나라도 비어 있으면 발송 없이 NotificationLog에 '테스트(미발송)'으로만 기록한다.
SOLAPI_API_KEY = os.environ.get('SOLAPI_API_KEY', '')
SOLAPI_API_SECRET = os.environ.get('SOLAPI_API_SECRET', '')
SOLAPI_PF_ID = os.environ.get('SOLAPI_PF_ID', '')  # 카카오 비즈니스 채널 연동 ID (KA01PF...)
SOLAPI_SENDER = os.environ.get('SOLAPI_SENDER', '')  # 등록된 발신번호 (알림톡 실패 시 문자 대체발송용)
SOLAPI_SMS_FALLBACK = os.environ.get('SOLAPI_SMS_FALLBACK', '1') == '1'
SOLAPI_TEMPLATE_ATTENDANCE = os.environ.get('SOLAPI_TEMPLATE_ATTENDANCE', '')  # 출석 알림 템플릿 ID
SOLAPI_TEMPLATE_ABSENCE = os.environ.get('SOLAPI_TEMPLATE_ABSENCE', '')  # 수업 시작 후 미출석 안내 템플릿 ID
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')  # 관리자 알림용 텔레그램 봇 토큰 (비면 꺼짐)
TELEGRAM_CHAT_IDS = os.environ.get('TELEGRAM_CHAT_IDS', '')    # 받을 채팅 ID (여러 명이면 쉼표로 구분)
SOLAPI_TEMPLATE_INVOICE = os.environ.get('SOLAPI_TEMPLATE_INVOICE', '')  # 학원비 청구/미납 안내 템플릿 ID
SOLAPI_TEMPLATE_SPECIAL = os.environ.get('SOLAPI_TEMPLATE_SPECIAL', '')  # 특강 예약 확정 안내 템플릿 ID
SOLAPI_TEMPLATE_SPECIAL_REMINDER = os.environ.get('SOLAPI_TEMPLATE_SPECIAL_REMINDER', '')  # 특강 하루 전 안내 템플릿 ID
# 알림톡 템플릿에 #{확인주소} 변수를 만들었을 때만 1로 (템플릿에 없는 변수를 보내면 발송이 실패할 수 있다)
SOLAPI_SPECIAL_INCLUDE_URL = os.environ.get('SOLAPI_SPECIAL_INCLUDE_URL', '0') == '1'
# 알림톡 '예약 확인' 버튼 주소(https://medulab.kr/special/r/#{예약코드}/)를 템플릿에 등록했을 때만 1로
SOLAPI_SPECIAL_BUTTON_CODE = os.environ.get('SOLAPI_SPECIAL_BUTTON_CODE', '0') == '1'
# 특강 신청이 들어오면 알려 줄 이메일(쉼표로 여러 개). 비워 두면 관리자(superuser) 이메일로 보낸다
SPECIAL_NOTIFY_EMAILS = [e.strip() for e in os.environ.get('SPECIAL_NOTIFY_EMAILS', '').split(',') if e.strip()]

# 학원 출석 체크 - 학생의 GPS 좌표가 학원 좌표 기준 반경 이내면 "학원에서 접속"으로 판정
ACADEMY_LATITUDE = os.environ.get('ACADEMY_LATITUDE', '')
ACADEMY_LONGITUDE = os.environ.get('ACADEMY_LONGITUDE', '')
ACADEMY_GEOFENCE_RADIUS_M = int(os.environ.get('ACADEMY_GEOFENCE_RADIUS_M', '150'))

# 포트원(PortOne) V2 결제 연동
PORTONE_STORE_ID = os.environ.get('PORTONE_STORE_ID', '')
PORTONE_CHANNEL_KEY_CARD = os.environ.get('PORTONE_CHANNEL_KEY_CARD', '')  # KG이니시스: 카드/실시간계좌이체/가상계좌
PORTONE_CHANNEL_KEY_KAKAOPAY = os.environ.get('PORTONE_CHANNEL_KEY_KAKAOPAY', '')
PORTONE_API_SECRET = os.environ.get('PORTONE_API_SECRET', '')
PORTONE_WEBHOOK_SECRET = os.environ.get('PORTONE_WEBHOOK_SECRET', '')

# Django 4.0+ 기본값(same-origin)은 결제창(KG이니시스 등)이 여는 카드사 인증 팝업의
# window.opener/popup.closed 접근을 차단해 "Cannot read properties of null (reading 'closed')"
# 오류 및 팝업차단 오작동을 유발한다. 팝업을 직접 연 창은 그 팝업을 계속 참조할 수 있도록 완화.
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin-allow-popups'

# 로그인 도우미 잠금 해제 비밀번호 (.env의 LOGIN_HELPER_PASSWORD 로 재정의 가능)
LOGIN_HELPER_PASSWORD = os.environ.get('LOGIN_HELPER_PASSWORD', 'medu2025!')
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
# 추가 Gemini API 키 (GEMINI_API_KEY_2, GEMINI_API_KEY_3 ... 최대 20개)
for _i in range(2, 21):
    _k = os.environ.get(f'GEMINI_API_KEY_{_i}', '')
    if _k:
        vars()[f'GEMINI_API_KEY_{_i}'] = _k

# SECURITY WARNING: 배포 시 False로 변경하세요!
DEBUG = True

ALLOWED_HOSTS = [
    'medulab.steam-making.com',
    'medulab.kr',
    'www.medulab.kr',
    '127.0.0.1',
    'localhost',
]

CSRF_TRUSTED_ORIGINS = [
    'https://medulab.steam-making.com',
    'https://medulab.kr',
    'https://www.medulab.kr',
]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    'arcade',
    'courses',
    'typing_practice',
    'django.contrib.sitemaps',
    'django.contrib.sites',
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',
    'allauth.socialaccount.providers.kakao',
]

MIDDLEWARE = [
    'medulab_arcade.legacy_host.LegacyHostRedirectMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'arcade.middleware.SocialOnboardingMiddleware',
    'arcade.ai_access.AIToolAccessMiddleware',
    'courses.lecture.LectureGuestMiddleware',
    'courses.course_access.ProgramAccessMiddleware',
    'courses.hidden_items.HiddenItemMiddleware',
]

ROOT_URLCONF = 'medulab_arcade.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'arcade.context_processors.nav_items',
                'arcade.context_processors.academy_info',
                'arcade.context_processors.checkin_modal',
            ],
        },
    },
]

WSGI_APPLICATION = 'medulab_arcade.wsgi.application'

# Database - SQLite(개발용), 배포 시 PostgreSQL 권장
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
        # 한 반 이상이 동시에 자동 저장해도 'database is locked' 대신 차례를 기다린다
        'OPTIONS': {'timeout': 20},
    }
}

# ---- 배포 시 PostgreSQL 설정 ----
# DATABASES = {
#     'default': {
#         'ENGINE': 'django.db.backends.postgresql',
#         'NAME': 'medulab_arcade',
#         'USER': 'your_db_user',
#         'PASSWORD': 'your_db_password',
#         'HOST': 'localhost',
#         'PORT': '5432',
#     }
# }

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'ko-kr'
TIME_ZONE = 'Asia/Seoul'
USE_I18N = True
USE_TZ = True

# Static files
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Media files (업로드된 학생 작품)
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
# 마이 리포트의 [수업갤러리] 버튼이 여는 학원 갤러리 (뒤에 ?school=메듀랩&student=이름 을 붙인다)
CLASS_GALLERY_URL = 'http://medu.ipdisk.co.kr:8000/%EA%B0%A4%EB%9F%AC%EB%A6%AC/gallery_index.html'
ROBOT_LESSON_DIR = BASE_DIR / 'robot_lessons_media'   # 로봇 수업 교재·조립서 그림 (저작물이라 저장소에 올리지 않고 회원에게만 보여 준다)
INQUIRY_MEDIA_DIR = BASE_DIR / 'inquiry_media'   # 교과연계탐구 학생 이미지 (권한 확인 후에만 보여 준다)
# 메듀코드(블록코딩 도구) 빌드 결과를 복사해 두는 폴더 (저장소에는 올리지 않고 서버에 직접 복사)
MEDUCODE_DIST = BASE_DIR / 'meducode_dist'
# 메듀코드 TTS (구글 Text-to-Speech). 키는 .env 에만 넣는다. 비어 있으면 음성 만들기가 안내와 함께 거절된다
GOOGLE_TTS_API_KEY = os.environ.get('GOOGLE_TTS_API_KEY', '')
MEDUCODE_TTS_VOICE = os.environ.get('MEDUCODE_TTS_VOICE', 'ko-KR-Standard-A')
MEDUCODE_TTS_USER_DAILY_CHARS = int(os.environ.get('MEDUCODE_TTS_USER_DAILY_CHARS', '500'))   # 회원 한 명의 하루 글자 수
MEDUCODE_TTS_MONTHLY_CHARS = int(os.environ.get('MEDUCODE_TTS_MONTHLY_CHARS', '1000000'))      # 전체의 한 달 글자 수
MEDUCODE_TTS_CACHE = BASE_DIR / 'meducode_tts_cache'   # 한 번 만든 음성 보관
MEDUCODE_EXAMPLES = BASE_DIR / 'meducode_examples'   # 관리자가 메듀코드에서 업데이트한 예제 (서버에 계속 보관)

# 업로드 파일 크기 제한 (50MB)
FILE_UPLOAD_MAX_MEMORY_SIZE = 52428800
DATA_UPLOAD_MAX_MEMORY_SIZE = 52428800

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# 로그인/로그아웃 리다이렉트
LOGIN_URL = '/accounts/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/'

X_FRAME_OPTIONS = 'SAMEORIGIN'

# Sites framework ID
SITE_ID = 1

# 인증 백엔드 설정 (이메일 및 아이디 로그인 지원)
AUTHENTICATION_BACKENDS = [
    'arcade.backends.EmailOrUsernameModelBackend',
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]

# 브라우저 종료 시 자동 로그아웃 (세션 쿠키 만료)
SESSION_EXPIRE_AT_BROWSER_CLOSE = True

# ── 소셜 로그인 (django-allauth: 구글 / 카카오) ──
ACCOUNT_EMAIL_VERIFICATION = 'none'
ACCOUNT_LOGIN_METHODS = {'username', 'email'}
SOCIALACCOUNT_LOGIN_ON_GET = True
SOCIALACCOUNT_AUTO_SIGNUP = True

SOCIALACCOUNT_PROVIDERS = {
    'google': {
        'APP': {
            'client_id': os.environ.get('GOOGLE_OAUTH_CLIENT_ID', ''),
            'secret': os.environ.get('GOOGLE_OAUTH_CLIENT_SECRET', ''),
            'key': '',
        },
        'SCOPE': ['profile', 'email'],
    },
    'kakao': {
        'APP': {
            'client_id': os.environ.get('KAKAO_CLIENT_ID', ''),
            'secret': os.environ.get('KAKAO_CLIENT_SECRET', ''),
            'key': '',
        },
        # 카카오 개발자 콘솔의 '동의항목'에서 승인된 항목만 요청해야 KOE006 오류가 나지 않음.
        'SCOPE': ['profile_nickname', 'account_email', 'name', 'birthday', 'birthyear', 'phone_number', 'shipping_address'],
    },
}

# 메듀랩 유튜브 화면(/youtube/)에 보여 줄 채널
MEDULAB_YOUTUBE_URL = 'https://www.youtube.com/@ai_medulab'
MEDULAB_YOUTUBE_CHANNEL_ID = 'UCLLxkMMAtGiuQXdPwyOkXdw'

"""메듀랩 3D 전시관: 수상·자격 액자 + 소원·응원 벽 + 회원 캐릭터."""
import json
import math
import os
import re
import tempfile
import time
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Award, Certification, ExhibitionAvatar, Project, WishMessage

HATS = ['none', 'cap', 'crown', 'wizard', 'headband']
HAIRS = ['short', 'long', 'ponytail', 'bun', 'none']
TOPS = ['tshirt', 'long', 'hoodie', 'vest']
BOTTOMS = ['pants', 'shorts', 'skirt']
OUTFITS = ['none', 'dress', 'uniform', 'labcoat', 'hanbok', 'astronaut']
ACCS = ['none', 'glasses', 'headphones', 'backpack', 'scarf', 'cape', 'wings', 'medal', 'bowtie']
FACES = ['😀', '😎', '🤩', '🥳', '🤖', '😺', '🐶', '🦊']
NOTE_COLORS = ['#fde68a', '#fecaca', '#bbf7d0', '#bfdbfe', '#ddd6fe', '#fbcfe8']
HEX = re.compile(r'^#[0-9a-fA-F]{6}$')
WISH_LIMIT = 40          # 벽에 붙여 보여 줄 최근 쪽지 수
WISH_PER_DAY = 10
WISH_GAP_SECONDS = 20


WORKS_LIMIT = 40
# 배움터 방: (이모지, 이름, 설명, URL 이름, 카드 색)
LEARN_CARDS = [
    ('🧩', '메듀코드', '블록을 쌓아 코딩을 배우고 미션을 풀어 봐요.', 'meducode', '#7c3aed'),
    ('🏫', '클래스(수업)', '내가 듣는 수업과 학습 자료를 볼 수 있어요.', 'student_course_list', '#0ea5e9'),
    ('🎨', '플레이존', '친구들이 만든 게임과 작품을 직접 해 봐요.', 'works_gallery', '#ec4899'),
    ('⌨️', '타자연습', '빠르고 정확하게! 타자 실력을 키워요.', 'typing_home', '#10b981'),
    ('🎮', '타자게임', '게임으로 즐기는 타자 대결.', 'typing_game', '#f59e0b'),
    ('🖱️', '마우스연습', '마우스와 친해지는 연습 놀이.', 'mouse_practice', '#6366f1'),
    ('🎟️', '특강', '특별 강의와 체험 프로그램 안내.', 'special_lecture_list', '#ef4444'),
]


def _default_nickname(user):
    name = (user.get_full_name() or user.first_name or user.username or '친구').strip()
    return name[:12] or '친구'


def _avatar_dict(av):
    return {'nickname': av.nickname, 'color': av.body_color, 'hat': av.hat, 'face': av.face, 'skin': av.skin,
            'hair': av.hair, 'hairColor': av.hair_color, 'top': av.top, 'bottom': av.bottom,
            'bottomColor': av.bottom_color, 'outfit': av.outfit, 'acc': av.acc}


def _wish_dict(w):
    return {'id': w.pk, 'nick': w.nickname, 'text': w.text, 'color': w.color,
            'date': timezone.localtime(w.created_at).strftime('%Y.%m.%d')}


def _json_body(request):
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except ValueError:
        return {}


def exhibition(request):
    awards = list(Award.objects.select_related('competition_type').order_by('-date_awarded', '-created_at'))
    certs = list(Certification.objects.order_by('-date_acquired', '-created_at'))
    wishes = list(WishMessage.objects.filter(is_visible=True)[:WISH_LIMIT])
    pending = list(WishMessage.objects.filter(is_pending=True).order_by('created_at')[:50]) if request.user.is_staff else []
    avatar = None
    if request.user.is_authenticated:
        av = ExhibitionAvatar.objects.filter(user=request.user).first()
        avatar = _avatar_dict(av) if av else {'nickname': _default_nickname(request.user), 'color': '#6D4BE0',
                                              'hat': 'none', 'face': '😀', 'skin': '#ffdcc0', 'hair': 'short',
                                              'hairColor': '#2b1b12', 'top': 'tshirt', 'bottom': 'pants',
                                              'bottomColor': '#334155', 'outfit': 'none', 'acc': 'none', 'new': True}
    works = [{
        'title': pr.title,
        'sub': f'{pr.author_display_name} · 플레이 {pr.play_count}회',
        'img': pr.thumbnail.url if pr.thumbnail else '',
        'emoji': pr.thumbnail_emoji, 'color': pr.color,
        'url': reverse('play', kwargs={'slug': pr.slug}), 'cta': '플레이하기',
    } for pr in Project.objects.filter(status='approved').exclude(slug='').order_by('-is_featured', '-created_at')[:WORKS_LIMIT]]
    learn = [{'title': f'{e} {n}', 'sub': d, 'img': '', 'emoji': e, 'color': c, 'url': reverse(u), 'cta': '가 보기'}
             for e, n, d, u, c in LEARN_CARDS]
    data = {
        'works': works,
        'learn': learn,
        'awards': [{
            'title': a.title or a.competition_name,
            'sub': f'{a.masked_name} · {a.award_name} · {a.date_awarded:%Y.%m.%d}',
            'img': a.thumbnail.url if a.thumbnail else '',
            'url': reverse('board_awards_detail', args=[a.pk]),
        } for a in awards],
        'certs': [{
            'title': c.title or c.cert_name,
            'sub': ' · '.join(x for x in [c.masked_name, c.grade, f'{c.date_acquired:%Y.%m.%d}'] if x),
            'img': c.thumbnail.url if c.thumbnail else '',
            'url': reverse('board_cert_detail', args=[c.pk]),
        } for c in certs],
        'wishes': [_wish_dict(w) for w in wishes],
        'pending': [_wish_dict(w) for w in pending],
        'avatar': avatar,
        'member': request.user.is_authenticated,
        'staff': request.user.is_staff,
        'options': {'hats': HATS, 'hairs': HAIRS, 'tops': TOPS, 'bottoms': BOTTOMS, 'outfits': OUTFITS, 'accs': ACCS, 'faces': FACES, 'noteColors': NOTE_COLORS, 'phrases': PHRASES},
        'urls': {'wish': reverse('exhibition_wish'), 'avatar': reverse('exhibition_avatar'),
                 'hide': '/exhibition/wish/0/hide/', 'review': '/exhibition/wish/0/review/', 'presence': reverse('exhibition_presence'), 'login': '/accounts/login/?next=/exhibition/'},
    }
    return render(request, 'arcade/exhibition.html', {
        'gallery_data': data, 'award_count': len(awards), 'cert_count': len(certs),
    })


@require_POST
def avatar_save(request):
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'error': '로그인한 회원만 캐릭터를 만들 수 있어요.'}, status=403)
    body = _json_body(request)
    nick = ' '.join(str(body.get('nickname', '')).split())[:12]
    color = str(body.get('color', ''))
    hat = str(body.get('hat', 'none'))
    face = str(body.get('face', '😀'))
    if not nick:
        return JsonResponse({'ok': False, 'error': '별명을 적어 주세요.'}, status=400)
    skin, hair_color, bottom_color = (str(body.get(k, d)) for k, d in (('skin', '#ffdcc0'), ('hairColor', '#2b1b12'), ('bottomColor', '#334155')))
    hair, top, bottom = (str(body.get(k, d)) for k, d in (('hair', 'short'), ('top', 'tshirt'), ('bottom', 'pants')))
    outfit, acc = (str(body.get(k, 'none')) for k in ('outfit', 'acc'))
    if (not all(HEX.match(c) for c in (color, skin, hair_color, bottom_color)) or hat not in HATS or face not in FACES
            or hair not in HAIRS or top not in TOPS or bottom not in BOTTOMS or outfit not in OUTFITS or acc not in ACCS):
        return JsonResponse({'ok': False, 'error': '고른 값이 올바르지 않아요.'}, status=400)
    av, _ = ExhibitionAvatar.objects.update_or_create(
        user=request.user, defaults={'nickname': nick, 'body_color': color, 'hat': hat, 'face': face, 'skin': skin,
                                     'hair': hair, 'hair_color': hair_color, 'top': top, 'bottom': bottom,
                                     'bottom_color': bottom_color, 'outfit': outfit, 'acc': acc})
    return JsonResponse({'ok': True, 'avatar': _avatar_dict(av)})


@require_POST
def wish_post(request):
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'error': '로그인한 회원만 쪽지를 붙일 수 있어요.'}, status=403)
    body = _json_body(request)
    text = ' '.join(str(body.get('text', '')).split())[:60]
    color = str(body.get('color', NOTE_COLORS[0]))
    if len(text) < 2:
        return JsonResponse({'ok': False, 'error': '두 글자 이상 적어 주세요.'}, status=400)
    if color not in NOTE_COLORS:
        color = NOTE_COLORS[0]
    now = timezone.now()
    mine = WishMessage.objects.filter(user=request.user)
    last = mine.first()
    if last and (now - last.created_at).total_seconds() < WISH_GAP_SECONDS:
        return JsonResponse({'ok': False, 'error': '조금 뒤에 다시 붙여 주세요. (20초에 한 장)'}, status=429)
    if mine.filter(created_at__gte=now - timedelta(days=1)).count() >= WISH_PER_DAY:
        return JsonResponse({'ok': False, 'error': '오늘은 쪽지를 모두 붙였어요. 내일 또 만나요!'}, status=429)
    av = ExhibitionAvatar.objects.filter(user=request.user).first()
    nick = av.nickname if av else _default_nickname(request.user)
    if request.user.is_staff:           # 관리자가 쓴 쪽지는 바로 붙고, 학생 쪽지는 승인 뒤에 붙어요
        w = WishMessage.objects.create(user=request.user, nickname=nick, text=text, color=color)
        return JsonResponse({'ok': True, 'wish': _wish_dict(w)})
    w = WishMessage.objects.create(user=request.user, nickname=nick, text=text, color=color,
                                   is_visible=False, is_pending=True)
    return JsonResponse({'ok': True, 'pending': True, 'wish': _wish_dict(w)})


@login_required
@require_POST
def wish_hide(request, pk):
    if not request.user.is_staff:
        return JsonResponse({'ok': False}, status=403)
    w = get_object_or_404(WishMessage, pk=pk)
    w.is_visible = False
    w.save(update_fields=['is_visible'])
    return JsonResponse({'ok': True})

@login_required
@require_POST
def wish_review(request, pk):
    """관리자가 대기 중인 쪽지를 승인(approve) 또는 거절(reject)해요."""
    if not request.user.is_staff:
        return JsonResponse({'ok': False}, status=403)
    w = get_object_or_404(WishMessage, pk=pk)
    action = _json_body(request).get('action')
    if action not in ('approve', 'reject'):
        return JsonResponse({'ok': False, 'error': '알 수 없는 동작이에요.'}, status=400)
    w.is_visible = action == 'approve'
    w.is_pending = False
    w.save(update_fields=['is_visible', 'is_pending'])
    return JsonResponse({'ok': True, 'wish': _wish_dict(w) if w.is_visible else None})

# ---------------------------------------------------------------- 같이 보기(접속자 위치 공유)
# 파일 하나가 접속자 한 명이에요. 서버가 여러 개의 일꾼(worker)으로 돌아도 같이 볼 수 있고, DB를 건드리지 않아요.
PRESENCE_DIR = os.path.join(tempfile.gettempdir(), 'medulab_exhibition_presence')
PRESENCE_TTL = 8             # 이 시간(초) 동안 소식이 없으면 나간 걸로 봐요
SAY_SECONDS = 6
MAX_OTHERS = 30
MIN_GAP = 0.4
PHRASES = ['안녕! 👋', '멋져요! 👍', '대단해요! 👏', '같이 구경해요 😊', '와~ 🤩', '화이팅! 💪']
ROOM_KEYS = {'lobby', 'awards', 'certs', 'works', 'learn', 'wall'}
GID = re.compile(r'^[a-z0-9]{8,16}$')
GUEST_AVATAR = {'nickname': '방문객', 'color': '#6D4BE0', 'hat': 'none', 'face': '🤖', 'skin': '#ffdcc0', 'hair': 'none',
                'hairColor': '#2b1b12', 'top': 'tshirt', 'bottom': 'pants', 'bottomColor': '#334155', 'outfit': 'none', 'acc': 'none'}


def _num(v, lim):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and abs(f) <= lim else None


def _read_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


@require_POST
def presence(request):
    body = _json_body(request)
    room = body.get('room')
    x, z, yaw = _num(body.get('x'), 300), _num(body.get('z'), 300), _num(body.get('yaw'), 100)
    if room not in ROOM_KEYS or x is None or z is None or yaw is None:
        return JsonResponse({'ok': False}, status=400)
    if request.user.is_authenticated:
        pid = f'u{request.user.pk}'
    else:
        gid = str(body.get('gid', ''))
        if not GID.match(gid):
            return JsonResponse({'ok': False}, status=400)
        pid = f'g{gid}'
    os.makedirs(PRESENCE_DIR, exist_ok=True)
    path = os.path.join(PRESENCE_DIR, pid + '.json')
    now = time.time()
    prev = _read_json(path) or {}
    if now - prev.get('ts', 0) < MIN_GAP:
        return JsonResponse({'ok': False}, status=429)
    cfg, cts = prev.get('cfg'), prev.get('cts', 0)
    if cfg is None or now - cts > 30:
        cts = now
        if request.user.is_authenticated:
            av = ExhibitionAvatar.objects.filter(user=request.user).first()
            cfg = _avatar_dict(av) if av else {**GUEST_AVATAR, 'nickname': _default_nickname(request.user)}
        else:
            cfg = GUEST_AVATAR
    say, sts = prev.get('say', ''), prev.get('sts', 0)
    idx = body.get('say')
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(PHRASES):
        say, sts = PHRASES[idx], now
    rec = {'id': pid, 'room': room, 'x': round(x, 2), 'z': round(z, 2), 'yaw': round(yaw, 2), 'cfg': cfg, 'cts': cts,
           'say': say, 'sts': sts, 'ts': now}
    tmp = path + f'.{os.getpid()}.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(rec, f, ensure_ascii=False)
    os.replace(tmp, path)

    others = []
    with os.scandir(PRESENCE_DIR) as it:
        for e in it:
            if not e.name.endswith('.json') or e.name == pid + '.json':
                continue
            r = _read_json(e.path)
            if not r:
                continue
            age = now - r.get('ts', 0)
            if age > 60:
                try:
                    os.remove(e.path)
                except OSError:
                    pass
                continue
            if age > PRESENCE_TTL or r.get('room') != room or len(others) >= MAX_OTHERS:
                continue
            others.append({'id': r['id'], 'cfg': r['cfg'], 'x': r['x'], 'z': r['z'], 'yaw': r['yaw'],
                           'say': r['say'] if now - r.get('sts', 0) < SAY_SECONDS else ''})
    return JsonResponse({'ok': True, 'others': others})

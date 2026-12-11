"""수업 바로가기: 수업이 있는 날 첫 화면에 학생용 바로가기 버튼을 띄운다 (관리자가 날짜·페이지를 설정)."""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import LessonShortcut

PAGE_CHOICES = [
    ('subject_inquiry', 'AI활용 교과연계탐구'),
    ('ai_prompts', 'AI활용 클래스'),
    ('student_course_list', '메듀랩 클래스'),
    ('special_lecture_list', '메듀랩 특강클래스'),
]


def _page_options():
    return [(reverse(name), label) for name, label in PAGE_CHOICES]


def _clean_url(raw):
    url = (raw or '').strip()
    if url.startswith('/') and not url.startswith('//'):
        return url
    if url.startswith('https://') or url.startswith('http://'):
        return url
    return ''


def _parse_date(raw):
    try:
        return date.fromisoformat((raw or '').strip())
    except ValueError:
        return None


@login_required
@user_passes_test(lambda u: u.is_staff)
def lesson_shortcut_admin(request):
    editing = None
    if request.GET.get('edit', '').isdigit():
        editing = LessonShortcut.objects.filter(pk=request.GET['edit']).first()
    today = timezone.localdate()
    items = list(LessonShortcut.objects.all().order_by('-start_date', '-id'))
    for item in items:
        if item.dates:
            days = item.date_list
            item.state = ('진행 중' if today.isoformat() in days
                          else '예정' if any(d > today.isoformat() for d in days) else '지남')
            item.date_labels = [date.fromisoformat(d) for d in days]
        else:
            item.state = ('진행 중' if item.start_date <= today <= item.last_date
                          else '예정' if item.start_date > today else '지남')
    return render(request, 'arcade/lesson_shortcuts_admin.html', {
        'items': items, 'editing': editing, 'pages': _page_options(),
        'custom_url': bool(editing and editing.url not in dict(_page_options())),
    })


@login_required
@user_passes_test(lambda u: u.is_staff)
@require_POST
def lesson_shortcut_save(request):
    title = ' '.join(request.POST.get('title', '').split())[:60]
    note = ' '.join(request.POST.get('note', '').split())[:100]
    picked = request.POST.get('page', '')
    url = _clean_url(request.POST.get('custom_url') if picked == 'custom' else picked)
    start = _parse_date(request.POST.get('start_date'))
    end = _parse_date(request.POST.get('end_date'))
    picked_days = []
    if request.POST.get('mode') == 'dates':
        picked_days = sorted({d for d in (_parse_date(x) for x in request.POST.get('dates', '').split(',')) if d})[:60]
        start = picked_days[0] if picked_days else None
        end = picked_days[-1] if picked_days else None
    pk = request.POST.get('id', '')
    back = reverse('lesson_shortcut_admin') + (f'?edit={pk}' if pk.isdigit() else '')
    if not title or not url or not start:
        messages.error(request, '제목, 이동할 페이지, 보여 줄 날짜를 모두 적어 주세요. (직접 입력한 주소는 / 또는 https:// 로 시작해야 해요)')
        return redirect(back)
    if end and end < start:
        messages.error(request, '끝 날짜가 시작 날짜보다 빠를 수 없어요.')
        return redirect(back)
    values = {'title': title, 'note': note, 'url': url, 'start_date': start,
              'end_date': end if end and end != start else None,
              'dates': (',' + ','.join(d.isoformat() for d in picked_days) + ',') if picked_days else '',
              'is_active': request.POST.get('is_active') == '1'}
    if pk.isdigit():
        shortcut = get_object_or_404(LessonShortcut, pk=pk)
        for key, value in values.items():
            setattr(shortcut, key, value)
        shortcut.save()
    else:
        LessonShortcut.objects.create(**values)
    messages.success(request, '저장했어요.')
    return redirect('lesson_shortcut_admin')


@login_required
@user_passes_test(lambda u: u.is_staff)
@require_POST
def lesson_shortcut_toggle(request, pk):
    """사용 여부를 켜고 끈다."""
    from django.http import JsonResponse
    shortcut = get_object_or_404(LessonShortcut, pk=pk)
    shortcut.is_active = not shortcut.is_active
    shortcut.save(update_fields=['is_active'])
    return JsonResponse({'ok': True, 'active': shortcut.is_active})


@login_required
@user_passes_test(lambda u: u.is_staff)
@require_POST
def lesson_shortcut_delete(request, pk):
    get_object_or_404(LessonShortcut, pk=pk).delete()
    messages.success(request, '삭제했어요.')
    return redirect('lesson_shortcut_admin')

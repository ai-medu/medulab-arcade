"""메듀랩 유튜브 화면 (메듀랩 갤러리와 같은 방식으로 채널 영상을 모아 보여준다)"""
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import YoutubeSyncState, YoutubeVideo
from .youtube_sync import sync_videos

PAGE_SIZE = 24
TABS = (('', '전체'), ('video', '동영상'), ('shorts', '쇼츠'))


def _tag(request):
    tag = request.GET.get('tag', '').strip()
    return tag if tag in dict(TABS) else ''


def _page(number, tag):
    videos = YoutubeVideo.objects.filter(is_excluded=False)
    if tag:
        videos = videos.filter(is_short=(tag == 'shorts'))
    return Paginator(videos, PAGE_SIZE).get_page(number)


def youtube_gallery(request):
    state = YoutubeSyncState.objects.filter(pk=1).first()
    # 1시간마다 새 영상을 확인하고, 직전에 실패했으면 더 길게 쉰다
    cooldown = timedelta(hours=6 if state and state.last_sync_error else 1)
    if not state or not state.last_attempted_at or timezone.now() - state.last_attempted_at > cooldown:
        sync_videos()

    tag = _tag(request)
    page_obj = _page(1, tag)
    return render(request, 'arcade/youtube_gallery.html', {
        'videos': page_obj,
        'page_obj': page_obj,
        'tabs': TABS,
        'current_tag': tag,
        'channel_url': settings.MEDULAB_YOUTUBE_URL,
    })


def youtube_gallery_more(request):
    page_obj = _page(request.GET.get('page', '2'), _tag(request))
    return JsonResponse({
        'html': render_to_string('arcade/_youtube_items.html', {'videos': page_obj}, request=request),
        'has_next': page_obj.has_next(),
        'next_page': page_obj.next_page_number() if page_obj.has_next() else None,
    })


@login_required
@user_passes_test(lambda user: user.is_staff)
@require_POST
def youtube_video_toggle_exclude(request, video_id):
    video = get_object_or_404(YoutubeVideo, video_id=video_id)
    video.is_excluded = not video.is_excluded
    video.save(update_fields=['is_excluded'])
    return JsonResponse({'success': True, 'is_excluded': video.is_excluded})


@login_required
@user_passes_test(lambda user: user.is_staff)
@require_POST
def youtube_gallery_sync(request):
    result = sync_videos()
    if not result['success']:
        messages.error(request, f"유튜브 동기화 실패: {result['error']}")
    elif result['partial']:
        messages.warning(request, f"유튜브 동기화: {result['error']} ({result['count']}개)")
    else:
        messages.success(request, f"유튜브 동기화 완료: {result['count']}개")
    return redirect('youtube_gallery')

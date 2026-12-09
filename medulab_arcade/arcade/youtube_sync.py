"""메듀랩 유튜브 채널의 영상 목록을 가져와 저장한다 (API 키 없이 공개 페이지 사용).

- RSS 피드: 유튜브가 공식으로 주는 목록. 최근 15개만 있지만 형식이 안정적이다.
- 재생목록 페이지: 채널의 전체 업로드 목록(한 번에 100개까지). 형식이 바뀌면 못 읽을 수 있는데,
  그때도 이미 저장한 영상은 남고 새 영상은 RSS로 계속 들어온다.
"""
import json
import logging
import re
import urllib.request
import xml.etree.ElementTree as ET

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import YoutubeSyncState, YoutubeVideo

logger = logging.getLogger(__name__)

FEED_URL = 'https://www.youtube.com/feeds/videos.xml?channel_id={}'
PLAYLIST_URL = 'https://www.youtube.com/playlist?list={}{}'
# 채널 ID의 'UC' 뒤에 붙는 자동 재생목록: UU=전체, UULF=일반 동영상, UUSH=쇼츠
ALL, LONG, SHORTS = 'UU', 'UULF', 'UUSH'
TIMEOUT = 6
VIDEO_ID = re.compile(r'^[\w-]{11}$')


def fetch(url):
    request = urllib.request.Request(url, headers={'Accept-Language': 'ko-KR', 'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.read().decode('utf-8')


def parse_feed(text):
    """[{video_id, title, published_at, is_short}] — 최신 영상부터"""
    ns = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015'}
    videos = []
    for entry in ET.fromstring(text.encode('utf-8')).findall('a:entry', ns):
        video_id = entry.findtext('yt:videoId', '', ns)
        if not VIDEO_ID.match(video_id):
            continue
        link = entry.find('a:link', ns)
        videos.append({
            'video_id': video_id,
            'title': entry.findtext('a:title', '', ns),
            'published_at': parse_datetime(entry.findtext('a:published', '', ns)),
            'is_short': link is not None and '/shorts/' in link.get('href', ''),
        })
    return videos


def _walk(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def parse_playlist(page):
    """([(video_id, title)], 목록이 끝까지 다 담겼는지) — 재생목록에 나온 순서(최신부터)"""
    match = re.search(r'var ytInitialData = (\{.*?\});</script>', page, re.S)
    if not match:
        return [], False
    items, seen, complete = [], set(), True
    for key, value in _walk(json.loads(match.group(1)).get('contents', {})):
        video_id, title = '', ''
        if key == 'continuationItemRenderer':
            complete = False
        elif key == 'lockupViewModel':
            video_id = value.get('contentId', '')
            title = (value.get('metadata', {}).get('lockupMetadataViewModel', {})
                     .get('title', {}).get('content', ''))
        elif key == 'playlistVideoRenderer':
            video_id = value.get('videoId', '')
            title = ''.join(run.get('text', '') for run in value.get('title', {}).get('runs', []))
        elif key == 'shortsLockupViewModel':
            video_id = next((v for k, v in _walk(value) if k == 'videoId'), '')
            title = value.get('overlayMetadata', {}).get('primaryText', {}).get('content', '')
        if VIDEO_ID.match(video_id) and video_id not in seen:
            seen.add(video_id)
            items.append((video_id, title))
    return items, complete and bool(items)


def _playlist(prefix, channel_id):
    try:
        return parse_playlist(fetch(PLAYLIST_URL.format(prefix, channel_id[2:])))
    except Exception:
        logger.warning('유튜브 재생목록(%s)을 읽지 못했습니다', prefix, exc_info=True)
        return [], False


def sync_videos():
    """{'success': bool, 'count': int, 'error': str, 'partial': bool}"""
    channel_id = settings.MEDULAB_YOUTUBE_CHANNEL_ID
    state, _ = YoutubeSyncState.objects.get_or_create(pk=1)
    # 먼저 시도 시각을 남겨 두어, 동시에 들어온 다른 방문자가 또 가져오지 않게 한다
    state.last_attempted_at = timezone.now()
    state.save(update_fields=['last_attempted_at'])

    try:
        feed = parse_feed(fetch(FEED_URL.format(channel_id)))
    except Exception:
        logger.warning('유튜브 RSS를 읽지 못했습니다', exc_info=True)
        feed = []
    uploads, complete = _playlist(ALL, channel_id)

    if not feed and not uploads:
        state.last_sync_error = '유튜브에서 영상 목록을 가져오지 못했습니다.'
        state.save(update_fields=['last_sync_error'])
        return {'success': False, 'count': 0, 'error': state.last_sync_error, 'partial': False}

    short_ids = {video_id for video_id, _ in _playlist(SHORTS, channel_id)[0]}
    long_ids = {video_id for video_id, _ in _playlist(LONG, channel_id)[0]}
    existing = {video.video_id: video for video in YoutubeVideo.objects.all()}
    feed_map = {item['video_id']: item for item in feed}

    # 순서값이 클수록 최신
    if uploads:
        order = {video_id: len(uploads) - i for i, (video_id, _) in enumerate(uploads)}
    else:
        top = max((video.sort_order for video in existing.values()), default=0)
        new = [item['video_id'] for item in reversed(feed) if item['video_id'] not in existing]
        order = {video_id: top + i for i, video_id in enumerate(new, 1)}
    titles = dict(uploads)

    ids = list(titles) + [video_id for video_id in feed_map if video_id not in titles]
    for video_id in ids:
        video = existing.get(video_id) or YoutubeVideo(video_id=video_id)
        item = feed_map.get(video_id)
        video.title = ((item and item['title']) or titles.get(video_id) or video.title)[:200]
        if item:
            video.published_at = item['published_at']
        if video_id in short_ids:
            video.is_short = True
        elif video_id in long_ids:
            video.is_short = False
        elif item:
            video.is_short = item['is_short']
        video.sort_order = order.get(video_id, video.sort_order)
        video.save()

    # 전체 목록을 끝까지 읽었을 때만, 채널에서 지워졌거나 비공개가 된 영상을 정리한다.
    # 목록이 갑자기 크게 줄었으면 잘못 읽은 것일 수 있어 지우지 않는다.
    if complete and len(uploads) >= len(existing) * 0.8:
        YoutubeVideo.objects.exclude(video_id__in=ids).delete()

    state.last_synced_at = timezone.now()
    state.last_sync_error = '' if uploads else '전체 목록을 읽지 못해 최근 영상만 갱신했습니다.'
    state.save(update_fields=['last_synced_at', 'last_sync_error'])
    return {'success': True, 'count': len(ids), 'error': state.last_sync_error, 'partial': not uploads}

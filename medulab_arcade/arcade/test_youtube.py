import json
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import youtube_sync
from .models import NavItem, YoutubeSyncState, YoutubeVideo

A, B, C = 'aaaaaaaaaaa', 'bbbbbbbbbbb', 'ccccccccccc'


def playlist(*ids, more=False):
    contents = [{'lockupViewModel': {'contentId': i, 'metadata': {'lockupMetadataViewModel': {
        'title': {'content': f'제목 {i[0]}'}}}}} for i in ids]
    if more:
        contents.append({'continuationItemRenderer': {}})
    return f'<script>var ytInitialData = {json.dumps({"contents": contents})};</script>'


def shorts(*ids):
    contents = [{'shortsLockupViewModel': {'onTap': {'reelWatchEndpoint': {'videoId': i}}}} for i in ids]
    return f'<script>var ytInitialData = {json.dumps({"contents": contents})};</script>'


def feed(*entries):
    body = ''.join(
        f'<entry><yt:videoId>{i}</yt:videoId><title>{title}</title>'
        f'<link rel="alternate" href="https://www.youtube.com/{path}{i}"/>'
        f'<published>2026-12-01T04:00:00+00:00</published></entry>' for i, title, path in entries)
    return ('<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom" '
            f'xmlns:yt="http://www.youtube.com/xml/schemas/2015">{body}</feed>')


def pages(**by_kind):
    def fetch(url):
        kind = ('feed' if 'feeds/' in url else 'long' if 'UULF' in url
                else 'shorts' if 'UUSH' in url else 'all')
        if kind not in by_kind:
            raise OSError('막힘')
        return by_kind[kind]
    return mock.patch.object(youtube_sync, 'fetch', side_effect=fetch)


class YoutubeSyncTests(TestCase):
    def test_collects_all_uploads_in_order_with_type_and_date(self):
        with pages(feed=feed((A, '새 쇼츠', 'shorts/')), all=playlist(A, B, C),
                   long=playlist(B, C), shorts=shorts(A)):
            self.assertEqual(youtube_sync.sync_videos()['count'], 3)
        videos = list(YoutubeVideo.objects.all())
        self.assertEqual([v.video_id for v in videos], [A, B, C])
        self.assertEqual([v.is_short for v in videos], [True, False, False])
        self.assertEqual(videos[0].title, '새 쇼츠')
        self.assertEqual(videos[1].title, '제목 b')
        self.assertIsNotNone(videos[0].published_at)

    def test_feed_only_adds_new_videos_on_top_and_keeps_old_ones(self):
        YoutubeVideo.objects.create(video_id=B, title='예전', sort_order=5)
        with pages(feed=feed((A, '새 영상', 'watch?v='), (B, '예전', 'watch?v='))):
            self.assertTrue(youtube_sync.sync_videos()['partial'])
        self.assertEqual([v.video_id for v in YoutubeVideo.objects.all()], [A, B])

    def test_removed_video_deleted_only_when_full_list_read(self):
        for n, video_id in enumerate((A, B, C)):
            YoutubeVideo.objects.create(video_id=video_id, sort_order=3 - n)
        extra = [YoutubeVideo.objects.create(video_id=f'ddddddddd{n:02d}') for n in range(7)]
        keep = [A, B] + [v.video_id for v in extra]
        with pages(all=playlist(*keep, more=True)):
            youtube_sync.sync_videos()
        self.assertEqual(YoutubeVideo.objects.count(), 10)
        with pages(all=playlist(A)):   # 갑자기 크게 줄면 지우지 않는다
            youtube_sync.sync_videos()
        self.assertEqual(YoutubeVideo.objects.count(), 10)
        with pages(all=playlist(*keep)):
            youtube_sync.sync_videos()
        self.assertFalse(YoutubeVideo.objects.filter(video_id=C).exists())

    def test_failure_keeps_videos_and_records_error(self):
        YoutubeVideo.objects.create(video_id=A)
        with pages():
            self.assertFalse(youtube_sync.sync_videos()['success'])
        self.assertEqual(YoutubeVideo.objects.count(), 1)
        self.assertTrue(YoutubeSyncState.objects.get().last_sync_error)


class YoutubePageTests(TestCase):
    def setUp(self):
        YoutubeSyncState.objects.create(pk=1, last_attempted_at=timezone.now())
        YoutubeVideo.objects.create(video_id=A, title='긴 영상', sort_order=2)
        YoutubeVideo.objects.create(video_id=B, title='짧은 영상', is_short=True, sort_order=1)

    def test_public_page_filters_and_menu_order(self):
        with mock.patch('arcade.youtube_views.sync_videos') as sync:
            res = self.client.get(reverse('youtube_gallery'))
            self.assertContains(res, '긴 영상')
            self.assertContains(res, '짧은 영상')
            self.assertNotContains(res, 'id="ytExclude"')
            res = self.client.get(reverse('youtube_gallery') + '?tag=shorts')
            self.assertNotContains(res, '긴 영상')
            sync.assert_not_called()
        gallery = NavItem.objects.get(url_name='instagram_gallery')
        youtube = NavItem.objects.get(url_name='youtube_gallery')
        self.assertEqual(gallery.name, '메듀랩 갤러리')
        self.assertEqual((youtube.section, youtube.order), (gallery.section, gallery.order + 1))
        self.assertEqual(NavItem.objects.filter(section=youtube.section, order=youtube.order).count(), 1)

    def test_stale_page_visit_syncs(self):
        YoutubeSyncState.objects.update(last_attempted_at=None)
        with mock.patch('arcade.youtube_views.sync_videos') as sync:
            self.client.get(reverse('youtube_gallery'))
        sync.assert_called_once()

    def test_only_staff_can_exclude(self):
        url = reverse('youtube_video_toggle_exclude', args=[A])
        self.client.force_login(User.objects.create_user('member', password='x'))
        self.client.post(url)
        self.assertFalse(YoutubeVideo.objects.get(video_id=A).is_excluded)
        self.client.force_login(User.objects.create_user('boss', password='x', is_staff=True))
        self.client.post(url)
        self.assertNotContains(self.client.get(reverse('youtube_gallery')), '긴 영상')

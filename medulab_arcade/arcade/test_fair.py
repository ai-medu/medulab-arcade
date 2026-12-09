import datetime
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import fair_crawl
from .models import Fair, FairSource


class FairCrawlTests(TestCase):
    def setUp(self):
        FairSource.objects.all().delete()
        self.source = FairSource.objects.create(name='테스트', url='https://example.com/list')
        self.soon = timezone.localdate() + datetime.timedelta(days=10)

    def crawl(self, items, links=None):
        with mock.patch.object(fair_crawl, 'fetch_chunks', return_value=(['글'], links or {})), \
                mock.patch.object(fair_crawl, 'ask_ai', return_value=items):
            return fair_crawl.crawl_source(self.source)

    def item(self, title='2027 광주 로봇 박람회', **extra):
        return {'title': title, 'start_date': self.soon.isoformat(), **extra}

    def test_adds_once_and_uses_page_link(self):
        links = {'3': 'https://example.com/detail/3'}
        self.assertEqual(self.crawl([self.item(link_id='3')], links), 1)
        self.assertEqual(self.crawl([self.item('광주로봇박람회')], links), 0)
        fair = Fair.objects.get()
        self.assertTrue(fair.is_crawled)
        self.assertEqual(fair.link, 'https://example.com/detail/3')

    def test_skips_ended_or_undated_and_unsafe_homepage(self):
        past = (timezone.localdate() - datetime.timedelta(days=1)).isoformat()
        added = self.crawl([
            {'title': '지난 축제', 'start_date': past},
            {'title': '날짜 없는 축제', 'start_date': ''},
            self.item(homepage='javascript:alert(1)'),
        ])
        self.assertEqual(added, 1)
        self.assertEqual(Fair.objects.get().link, self.source.url)

    def test_deleted_crawled_fair_does_not_come_back(self):
        self.crawl([self.item()])
        self.client.force_login(User.objects.create_superuser('boss', 'boss@example.com', None))
        self.client.post(reverse('board_fair_delete', args=[Fair.objects.get().pk]))
        self.assertEqual(self.crawl([self.item()]), 0)
        self.assertNotContains(self.client.get(reverse('board_fair')), '광주 로봇 박람회')

    def test_month_placeholders_roll_into_next_year(self):
        urls = fair_crawl.month_urls('https://example.com/?y={year}&m={month}', datetime.date(2026, 12, 9))
        self.assertEqual(urls[:2], ['https://example.com/?y=2026&m=12', 'https://example.com/?y=2027&m=1'])
        self.assertEqual(len(urls), fair_crawl.MONTHS_AHEAD)

    def test_paging_stops_when_page_has_no_dates(self):
        pages = [('행사 2027-01-02', {}), ('전시일정이 없습니다', {})]
        with mock.patch.object(fair_crawl, 'fetch_page', side_effect=pages) as fetch:
            chunks, _ = fair_crawl.fetch_chunks('https://example.com/?page={page}', datetime.date(2026, 12, 9))
        self.assertEqual(chunks, ['행사 2027-01-02'])
        self.assertEqual(fetch.call_count, 2)

    def test_internal_address_is_refused(self):
        with self.assertRaises(ValueError):
            fair_crawl.fetch_page('http://127.0.0.1:8000/admin/')

    def test_source_pages_are_staff_only(self):
        self.assertEqual(self.client.get(reverse('board_fair_sources')).status_code, 302)
        self.client.force_login(User.objects.create_superuser('boss', 'boss@example.com', None))
        self.assertContains(self.client.get(reverse('board_fair_sources')), self.source.url)
        self.assertContains(self.client.get(reverse('board_fair')), '수집 링크 설정')

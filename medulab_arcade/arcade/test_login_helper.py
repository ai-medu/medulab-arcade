import json

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from .models import SiteConfig


class LoginHelperGroupsTest(TestCase):
    def setUp(self):
        self.boss = Client()
        self.boss.force_login(User.objects.create_user('boss', password='x', is_staff=True))
        self.url = reverse('api_login_helper_groups_save')

    def save(self, client, groups):
        return client.post(self.url, json.dumps({'groups': groups}), content_type='application/json')

    def test_staff_saves_groups_and_page_shows_them(self):
        res = self.save(self.boss, [{'name': ' 김  강사 ', 'start': '1', 'end': 20}, {'name': '이강사', 'start': 21, 'end': 40}])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['groups'][0], {'name': '김 강사', 'start': 1, 'end': 20})
        page = Client().get(reverse('login_helper'))
        self.assertContains(page, '이강사')
        self.assertContains(page, 'lhGroupBar')
        self.assertEqual(len(json.loads(SiteConfig.get_value('lh_groups'))), 2)
        self.assertEqual(self.save(self.boss, []).status_code, 200)   # 모두 지우기
        self.assertEqual(json.loads(SiteConfig.get_value('lh_groups')), [])

    def test_rejects_bad_groups(self):
        for groups in ([{'name': 'A', 'start': 1, 'end': 10}, {'name': 'B', 'start': 10, 'end': 12}],   # 겹침
                       [{'name': 'A', 'start': 5, 'end': 2}], [{'name': 'A', 'start': 0, 'end': 5}],
                       [{'name': 'A', 'start': 1, 'end': 101}], [{'name': '', 'start': 1, 'end': 5}],
                       [{'name': 'A', 'start': 'x', 'end': 5}], 'nope'):
            self.assertEqual(self.save(self.boss, groups).status_code, 400, groups)
        self.assertIsNone(SiteConfig.get_value('lh_groups'))

    def test_only_staff_can_save(self):
        teacher = Client()
        teacher.force_login(User.objects.create_user('t1', password='x'))
        for client in (Client(), teacher):
            self.assertEqual(self.save(client, [{'name': 'A', 'start': 1, 'end': 5}]).status_code, 403)
        self.assertIsNone(SiteConfig.get_value('lh_groups'))


class LoginHelperForwardHelpTest(TestCase):
    def test_admin_sees_forwarding_guide_with_copyable_commands(self):
        admin = Client()
        admin.force_login(User.objects.create_user('boss2', password='x', is_staff=True))
        page = admin.get(reverse('login_helper'))
        self.assertContains(page, '자동전달 설정방법')
        self.assertContains(page, 'Connect-ExchangeOnline -UserPrincipalName admin@makinglab.onmicrosoft.com')
        self.assertContains(page, 'Set-Mailbox -Identity $mbx')
        self.assertNotContains(Client().get(reverse('login_helper')), 'Set-Mailbox')


class LoginHelperCountTest(TestCase):
    def setUp(self):
        self.boss = Client()
        self.boss.force_login(User.objects.create_user('boss3', password='x', is_staff=True))
        self.url = reverse('api_login_helper_count_save')

    def post(self, client, count):
        return client.post(self.url, json.dumps({'count': count}), content_type='application/json')

    def test_default_is_100_and_admin_can_raise(self):
        self.assertContains(Client().get(reverse('login_helper')), 'microsoft: 100 }')
        self.assertEqual(self.post(self.boss, 200).status_code, 200)
        page = Client().get(reverse('login_helper'))
        self.assertContains(page, 'microsoft: 200 }')
        self.assertContains(page, '1~200')

    def test_only_staff_and_bounds(self):
        self.assertEqual(self.post(Client(), 200).status_code, 403)
        for bad in (0, 1001, 'abc'):
            self.assertEqual(self.post(self.boss, bad).status_code, 400)

    def test_cannot_shrink_below_existing_group_and_groups_use_new_limit(self):
        self.post(self.boss, 200)
        groups = reverse('api_login_helper_groups_save')
        ok = self.boss.post(groups, json.dumps({'groups': [{'name': '김', 'start': 101, 'end': 200}]}),
                            content_type='application/json')
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.post(self.boss, 150).status_code, 400)

    def test_google_count_and_modal(self):
        page = Client().get(reverse('login_helper'))
        self.assertContains(page, 'google: 49')
        self.assertNotContains(page, 'id="lhCountOverlay"')          # 모달은 관리자에게만
        ok = self.boss.post(self.url, json.dumps({'platform': 'google', 'count': 80}), content_type='application/json')
        self.assertEqual(ok.status_code, 200)
        page = self.boss.get(reverse('login_helper'))
        self.assertContains(page, 'google: 80')
        self.assertContains(page, 'Google 계정 (1~80)')
        self.assertContains(page, 'id="lhCountOverlay"')
        self.assertEqual(self.post(self.boss, 150).status_code, 200)      # platform 생략 = microsoft
        self.assertContains(self.boss.get(reverse('login_helper')), 'microsoft: 150')
        bad = self.boss.post(self.url, json.dumps({'platform': 'canva', 'count': 5}), content_type='application/json')
        self.assertEqual(bad.status_code, 400)

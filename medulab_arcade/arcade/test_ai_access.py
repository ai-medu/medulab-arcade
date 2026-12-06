from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import AIToolAccess


class AIToolAccessTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('adm', password='x', is_staff=True)
        self.url = reverse('ai_explorer')

    def set_mode(self, mode):
        AIToolAccess.objects.update_or_create(key='ai_explorer', defaults={'mode': mode})

    def test_default_is_public(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_card_only_shows_locked_card_and_blocks_page(self):
        self.set_mode('card_only')
        self.assertEqual(self.client.get(self.url).status_code, 403)
        hub = self.client.get(reverse('ai_prompts'))
        self.assertContains(hub, '생성형 AI 탐구 질문 만들기')
        self.assertNotContains(hub, 'href="%s"' % self.url)
        self.assertContains(hub, '🔒')

    def test_private_blocks_page_and_hides_program_card(self):
        self.set_mode('private')
        self.assertEqual(self.client.get(self.url).status_code, 403)
        hub = self.client.get(reverse('ai_prompts'))
        self.assertNotContains(hub, '생성형 AI 체험')            # 전체 비공개 카드는 숨김
        self.assertNotContains(hub, 'href="%s"' % self.url)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse('ai_prompts')), '생성형 AI 체험')   # 관리자는 보임

    def test_program_wide_setting_applies_to_all_its_tools(self):
        self.client.force_login(self.staff)
        res = self.client.post(reverse('ai_prompts_access'), data='{"program":1,"mode":"private"}', content_type='application/json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(AIToolAccess.objects.get(key='ai_explorer').mode, 'private')
        self.assertContains(self.client.get(reverse('ai_prompts')), 'data-program="1"')
        bad = self.client.post(reverse('ai_prompts_access'), data='{"program":999,"mode":"private"}', content_type='application/json')
        self.assertEqual(bad.status_code, 400)

    def test_staff_always_allowed(self):
        self.set_mode('private')
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertContains(self.client.get(reverse('ai_prompts')), '생성형 AI 탐구 질문 만들기')

    def test_other_cards_unaffected(self):
        self.set_mode('private')
        self.assertEqual(self.client.get(reverse('ai_image_creator')).status_code, 200)

    def test_only_staff_can_change_setting(self):
        post = lambda: self.client.post(reverse('ai_prompts_access'), data='{"key":"ai_explorer","mode":"private"}',
                                        content_type='application/json')
        self.assertEqual(post().status_code, 302)       # 로그인 필요
        self.assertFalse(AIToolAccess.objects.exists())
        self.client.force_login(self.staff)
        self.assertEqual(post().status_code, 200)
        self.assertEqual(AIToolAccess.objects.get(key='ai_explorer').mode, 'private')
        bad = self.client.post(reverse('ai_prompts_access'), data='{"key":"nope","mode":"private"}',
                               content_type='application/json')
        self.assertEqual(bad.status_code, 400)

    def test_setting_selects_are_on_each_card_for_staff_only(self):
        self.assertNotContains(self.client.get(reverse('ai_prompts')), 'apSaveAccess')
        self.client.force_login(self.staff)
        hub = self.client.get(reverse('ai_prompts'))
        self.assertContains(hub, 'data-program="1"')

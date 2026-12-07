from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import AIToolAccess, UserProfile


def make_user(name, user_type, approved=True):
    u = User.objects.create_user(name, password='x')
    p, _ = UserProfile.objects.get_or_create(user=u)
    p.user_type = user_type
    p.is_approved = approved
    p.onboarding_complete = True
    p.save()
    return u


class AIToolAccessTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('adm', password='x', is_staff=True)
        self.url = reverse('ai_explorer')

    def set_mode(self, mode):
        AIToolAccess.objects.update_or_create(key='ai_explorer', defaults={'mode': mode})

    def status_for(self, user):
        self.client.logout()
        if user:
            self.client.force_login(user)
        return self.client.get(self.url).status_code

    def test_default_is_public(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_member_mode_needs_login(self):
        self.set_mode('member')
        self.assertEqual(self.status_for(None), 403)
        self.assertEqual(self.status_for(make_user('g1', 'general')), 200)
        self.assertEqual(self.status_for(make_user('g2', 'general', approved=False)), 403)

    def test_teacher_mode(self):
        self.set_mode('teacher')
        self.assertEqual(self.status_for(make_user('t1', 'teacher')), 200)
        self.assertEqual(self.status_for(make_user('t2', 'medulab_teacher')), 200)
        self.assertEqual(self.status_for(make_user('s1', 'medulab_member')), 403)
        self.assertEqual(self.status_for(make_user('g3', 'general')), 403)

    def test_medulab_mode(self):
        self.set_mode('medulab')
        for i, t in enumerate(['medulab_member', 'medulab_parent', 'medulab_teacher']):
            self.assertEqual(self.status_for(make_user('m%d' % i, t)), 200, t)
        self.assertEqual(self.status_for(make_user('g4', 'general')), 403)
        self.assertEqual(self.status_for(make_user('t3', 'teacher')), 403)
        self.assertEqual(self.status_for(None), 403)

    def test_staff_mode(self):
        self.set_mode('staff')
        self.assertEqual(self.status_for(make_user('st1', 'medulab_staff')), 200)
        self.assertEqual(self.status_for(make_user('st2', 'medulab_member')), 403)
        self.assertEqual(self.status_for(make_user('st3', 'medulab_teacher')), 403)

    def test_restricted_card_shows_locked_button_to_others(self):
        self.set_mode('teacher')
        hub = self.client.get(reverse('ai_prompts'))
        self.assertContains(hub, '생성형 AI 탐구 질문 만들기')
        self.assertNotContains(hub, 'href="%s"' % self.url)
        self.assertContains(hub, '🔒')
        self.client.force_login(make_user('t4', 'teacher'))
        self.assertContains(self.client.get(reverse('ai_prompts')), 'href="%s"' % self.url)

    def test_private_blocks_page_and_hides_program_card(self):
        self.set_mode('private')
        self.assertEqual(self.client.get(self.url).status_code, 403)
        hub = self.client.get(reverse('ai_prompts'))
        self.assertNotContains(hub, '생성형 AI 체험')            # 전체 비공개 카드는 숨김
        self.assertNotContains(hub, 'href="%s"' % self.url)
        self.assertEqual(self.status_for(make_user('t5', 'medulab_teacher')), 403)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse('ai_prompts')), '생성형 AI 체험')   # 관리자는 보임

    def test_staff_always_allowed(self):
        for mode in ('private', 'teacher', 'medulab', 'member'):
            self.set_mode(mode)
            self.assertEqual(self.status_for(self.staff), 200, mode)

    def test_other_cards_unaffected(self):
        self.set_mode('private')
        self.assertEqual(self.client.get(reverse('ai_image_creator')).status_code, 200)

    def test_count_line_removed(self):
        self.assertNotContains(self.client.get(reverse('ai_prompts')), '현재 이용 가능')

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
        old = self.client.post(reverse('ai_prompts_access'), data='{"key":"ai_explorer","mode":"card_only"}',
                               content_type='application/json')
        self.assertEqual(old.status_code, 400)

    def test_program_wide_setting_applies_to_all_its_tools(self):
        self.client.force_login(self.staff)
        res = self.client.post(reverse('ai_prompts_access'), data='{"program":1,"mode":"medulab"}',
                               content_type='application/json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(AIToolAccess.objects.get(key='ai_explorer').mode, 'medulab')
        self.assertContains(self.client.get(reverse('ai_prompts')), 'data-program="1"')
        bad = self.client.post(reverse('ai_prompts_access'), data='{"program":999,"mode":"private"}',
                               content_type='application/json')
        self.assertEqual(bad.status_code, 400)

    def test_setting_controls_visible_to_staff_only(self):
        self.assertNotContains(self.client.get(reverse('ai_prompts')), 'apSaveAccess')
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse('ai_prompts')), 'apSaveAccess')

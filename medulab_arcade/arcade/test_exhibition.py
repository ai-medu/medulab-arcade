import json

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import ExhibitionAvatar, WishMessage

User = get_user_model()


def post_json(client, url, data):
    return client.post(url, json.dumps(data), content_type='application/json')


class ExhibitionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('kid', password='pw12345!', first_name='철수')
        self.boss = User.objects.create_user('boss', password='pw12345!', is_staff=True)
        self.client_kid = Client(); self.client_kid.force_login(self.user)
        self.client_boss = Client(); self.client_boss.force_login(self.boss)

    def test_page_is_public(self):
        res = Client().get(reverse('exhibition'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'exData')
        self.assertContains(res, 'vendor/three.module.min.js')

    def test_guest_cannot_write(self):
        self.assertEqual(post_json(Client(), reverse('exhibition_wish'), {'text': '안녕하세요'}).status_code, 403)
        self.assertEqual(post_json(Client(), reverse('exhibition_avatar'), {'nickname': 'a'}).status_code, 403)

    def test_member_saves_avatar_and_it_validates(self):
        url = reverse('exhibition_avatar')
        ok = post_json(self.client_kid, url, {'nickname': '코딩왕', 'color': '#ef4444', 'hat': 'crown', 'face': '😎'})
        self.assertEqual(ok.status_code, 200)
        av = ExhibitionAvatar.objects.get(user=self.user)
        self.assertEqual((av.nickname, av.hat, av.face), ('코딩왕', 'crown', '😎'))
        for bad in ({'nickname': '', 'color': '#ef4444', 'hat': 'none', 'face': '😀'},
                    {'nickname': 'x', 'color': 'red', 'hat': 'none', 'face': '😀'},
                    {'nickname': 'x', 'color': '#ef4444', 'hat': 'laser', 'face': '😀'},
                    {'nickname': 'x', 'color': '#ef4444', 'hat': 'none', 'face': '<b>'}):
            self.assertEqual(post_json(self.client_kid, url, bad).status_code, 400)
        self.assertContains(self.client_kid.get(reverse('exhibition')), '코딩왕')

    def test_wish_post_rate_limit_and_hide(self):
        url = reverse('exhibition_wish')
        res = post_json(self.client_kid, url, {'text': '  쪽지하나둘셋  ', 'color': '#bfdbfe'})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()['pending'])
        w = WishMessage.objects.get()
        self.assertEqual((w.text, w.color, w.nickname), ('쪽지하나둘셋', '#bfdbfe', '철수'))
        self.assertTrue(w.is_pending and not w.is_visible)
        self.assertEqual(Client().get(reverse('exhibition')).context['gallery_data']['wishes'], [])    # 승인 전에는 안 보여요
        review = reverse('exhibition_wish_review', args=[w.pk])
        self.assertEqual(post_json(self.client_kid, review, {'action': 'approve'}).status_code, 403)
        self.assertEqual(post_json(self.client_boss, review, {'action': 'oops'}).status_code, 400)
        self.assertEqual([x['text'] for x in self.client_boss.get(reverse('exhibition')).context['gallery_data']['pending']], ['쪽지하나둘셋'])  # 관리자에겐 대기 목록으로
        self.assertEqual(self.client_kid.get(reverse('exhibition')).context['gallery_data']['pending'], [])
        self.assertEqual(post_json(self.client_boss, review, {'action': 'approve'}).status_code, 200)
        w.refresh_from_db(); self.assertTrue(w.is_visible and not w.is_pending)
        self.assertEqual([x['text'] for x in Client().get(reverse('exhibition')).context['gallery_data']['wishes']], ['쪽지하나둘셋'])
        self.assertEqual(post_json(self.client_kid, url, {'text': '또 쓸래요'}).status_code, 429)   # 20초 제한
        self.assertEqual(post_json(self.client_boss, url, {'text': '가'}).status_code, 400)          # 너무 짧음
        # 숨기기는 관리자만
        hide = reverse('exhibition_wish_hide', args=[w.pk])
        self.assertEqual(self.client_kid.post(hide).status_code, 403)
        self.assertEqual(self.client_boss.post(hide).status_code, 200)
        w.refresh_from_db(); self.assertFalse(w.is_visible)
        self.assertNotContains(Client().get(reverse('exhibition')), '쪽지하나둘셋')

    def test_bad_color_falls_back(self):
        post_json(self.client_kid, reverse('exhibition_wish'), {'text': '색이 이상해요', 'color': 'javascript:1'})
        self.assertEqual(WishMessage.objects.get().color, '#fde68a')

    def test_reject_and_staff_post_is_instant(self):
        post_json(self.client_kid, reverse('exhibition_wish'), {'text': '거절될 쪽지'})
        w = WishMessage.objects.get()
        post_json(self.client_boss, reverse('exhibition_wish_review', args=[w.pk]), {'action': 'reject'})
        w.refresh_from_db(); self.assertFalse(w.is_visible or w.is_pending)
        res = post_json(self.client_boss, reverse('exhibition_wish'), {'text': '선생님 응원'})
        self.assertFalse(res.json().get('pending', False))
        self.assertTrue(WishMessage.objects.get(text='선생님 응원').is_visible)

    def test_works_and_learn_rooms(self):
        from .models import Project
        Project.objects.create(title='내 게임', slug='my-game', description='d', author=self.user,
                               author_display_name='철수 초5', status='approved')
        Project.objects.create(title='심사중', slug='wait', description='d', author=self.user,
                               author_display_name='철수 초5', status='pending')
        d = Client().get(reverse('exhibition')).context['gallery_data']
        self.assertEqual([w['title'] for w in d['works']], ['내 게임'])
        self.assertEqual(d['works'][0]['url'], '/play/my-game/')
        self.assertTrue(len(d['learn']) >= 5 and all(c['url'].startswith('/') for c in d['learn']))

    def test_presence_shows_others_in_same_room_only(self):
        import shutil, os
        from . import exhibition
        shutil.rmtree(exhibition.PRESENCE_DIR, ignore_errors=True)
        url = reverse('exhibition_presence')
        base = {'room': 'lobby', 'x': 1, 'z': 2, 'yaw': 0}
        # 비회원은 gid가 있어야 하고, 처음엔 혼자예요
        self.assertEqual(post_json(Client(), url, base).status_code, 400)
        g = Client()
        self.assertEqual(post_json(g, url, {**base, 'gid': 'abcdefgh1234'}).json()['others'], [])
        post_json(self.client_kid, reverse('exhibition_avatar'), {'nickname': '코딩왕', 'color': '#ef4444', 'hat': 'crown', 'face': '😎'})
        res = post_json(self.client_kid, url, {**base, 'x': 3, 'say': 1}).json()
        self.assertEqual([o['cfg']['nickname'] for o in res['others']], ['방문객'])
        # 비회원 쪽에서는 회원이 보이고, 정해 둔 말이 보여요 (같은 방일 때만)
        import time; time.sleep(0.45)
        seen = post_json(g, url, {**base, 'gid': 'abcdefgh1234'}).json()['others']
        self.assertEqual((seen[0]['cfg']['nickname'], seen[0]['cfg']['hat'], seen[0]['say']), ('코딩왕', 'crown', '멋져요! 👍'))
        time.sleep(0.45)
        self.assertEqual(post_json(g, url, {**base, 'gid': 'abcdefgh1234', 'room': 'wall'}).json()['others'], [])
        # 이상한 값은 거절
        self.assertEqual(post_json(self.client_boss, url, {'room': 'moon', 'x': 0, 'z': 0, 'yaw': 0}).status_code, 400)
        self.assertEqual(post_json(self.client_boss, url, {**base, 'x': 'abc'}).status_code, 400)
        shutil.rmtree(exhibition.PRESENCE_DIR, ignore_errors=True)

    def test_outfit_fields_saved_and_validated(self):
        url = reverse('exhibition_avatar')
        full = {'nickname': '패션왕', 'color': '#ef4444', 'hat': 'none', 'face': '😎', 'skin': '#d99a6c', 'hair': 'ponytail',
                'hairColor': '#5a3a22', 'top': 'hoodie', 'bottom': 'skirt', 'bottomColor': '#1f2a44', 'outfit': 'hanbok', 'acc': 'wings'}
        self.assertEqual(post_json(self.client_kid, url, full).status_code, 200)
        av = ExhibitionAvatar.objects.get(user=self.user)
        self.assertEqual((av.hair, av.top, av.bottom, av.outfit, av.acc, av.skin), ('ponytail', 'hoodie', 'skirt', 'hanbok', 'wings', '#d99a6c'))
        d = self.client_kid.get(reverse('exhibition')).context['gallery_data']['avatar']
        self.assertEqual((d['outfit'], d['acc'], d['hairColor']), ('hanbok', 'wings', '#5a3a22'))
        for bad in ({'outfit': 'rocket'}, {'acc': '<x>'}, {'hair': 'afro'}, {'top': 'x'}, {'bottom': 'x'}, {'skin': 'brown'}, {'bottomColor': 'red'}):
            self.assertEqual(post_json(self.client_kid, url, {**full, **bad}).status_code, 400, bad)

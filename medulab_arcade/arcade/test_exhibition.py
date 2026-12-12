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
        w = WishMessage.objects.get()
        self.assertEqual((w.text, w.color, w.nickname), ('쪽지하나둘셋', '#bfdbfe', '철수'))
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

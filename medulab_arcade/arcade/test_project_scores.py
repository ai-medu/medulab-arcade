import json

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from .models import Project, ProjectScore, UserProfile


class ProjectScoresTests(TestCase):
    def setUp(self):
        self.author = User.objects.create_user('author', password='x')
        self.project = Project.objects.create(
            title='공 게임', slug='ball-test', description='d', author=self.author,
            author_display_name='작성자', status='approved')
        self.url = reverse('project_scores', args=['ball-test'])

    def _user(self, username, nickname='', real_name=''):
        user = User.objects.create_user(username, password='x')
        UserProfile.objects.update_or_create(user=user, defaults={'nickname': nickname, 'real_name': real_name})
        return user

    def _post(self, client, score):
        return client.post(self.url, json.dumps({'score': score}), content_type='application/json')

    def test_guest_sees_ranking_but_cannot_submit(self):
        ProjectScore.objects.create(project=self.project, user=self._user('a20150101', nickname='에이'), score=50)
        guest = Client()
        data = guest.get(self.url).json()
        self.assertFalse(data['logged_in'])
        self.assertEqual(data['top'], [{'name': '에이', 'score': 50.0}])
        self.assertEqual(self._post(guest, 10).status_code, 401)

    def test_only_higher_score_replaces_and_one_row_per_user(self):
        user = self._user('b20150101', real_name='비')
        client = Client()
        client.force_login(user)
        self._post(client, 30.04)
        self._post(client, 20)
        data = self._post(client, 45.5).json()
        self.assertEqual(ProjectScore.objects.filter(user=user).count(), 1)
        self.assertEqual(data['me'], {'score': 45.5, 'rank': 1})

    def test_username_with_birthdate_is_never_exposed(self):
        user = self._user('c20150101')
        client = Client()
        client.force_login(user)
        data = self._post(client, 5).json()
        self.assertEqual(data['top'][0]['name'], '익명')
        self.assertNotIn('20150101', json.dumps(data, ensure_ascii=False))

    def test_rejects_bad_scores(self):
        client = Client()
        client.force_login(self._user('d'))
        for bad in ('abc', -1, 10 ** 9, None, float('nan')):
            self.assertEqual(self._post(client, bad).status_code, 400, bad)

    def test_ranking_order_and_top_ten(self):
        for i in range(12):
            ProjectScore.objects.create(project=self.project, user=self._user(f'u{i}', nickname=f'n{i}'), score=i)
        top = Client().get(self.url).json()['top']
        self.assertEqual(len(top), 10)
        self.assertEqual(top[0]['name'], 'n11')

    def test_unapproved_project_is_hidden(self):
        Project.objects.filter(pk=self.project.pk).update(status='pending')
        self.assertEqual(Client().get(self.url).status_code, 404)

    def test_only_top_ten_are_kept(self):
        for i in range(10):
            ProjectScore.objects.create(project=self.project, user=self._user(f'k{i}', nickname=f'k{i}'), score=100 + i)
        low = Client()
        low.force_login(self._user('low', nickname='low'))
        data = self._post(low, 50).json()
        self.assertEqual(ProjectScore.objects.filter(project=self.project).count(), 10)
        self.assertIsNone(data['me'])
        high = Client()
        high.force_login(self._user('high', nickname='high'))
        data = self._post(high, 500).json()
        self.assertEqual(ProjectScore.objects.filter(project=self.project).count(), 10)
        self.assertEqual(data['me'], {'score': 500.0, 'rank': 1})
        self.assertFalse(ProjectScore.objects.filter(project=self.project, score=100).exists())
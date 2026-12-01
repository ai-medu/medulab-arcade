from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from arcade.badge_service import get_completed_program_ids

from .models import Chapter, Item, LearningProgram, UserProgress


class MockExamBase(TestCase):
    def setUp(self):
        self.program = LearningProgram.objects.create(name='AICE Junior', is_active=True)
        self.chapter = Chapter.objects.create(program=self.program, number=7, title='모의고사',
                                              content='학습목표: 모의고사 7회를 ... 1회 ... 7회')
        self.open = Item.objects.create(chapter=self.chapter, number=1, key='m1', title='모의고사 1회 공개',
                                        item_type='objective', answer_code='OK')
        self.secret = Item.objects.create(chapter=self.chapter, number=2, key='m2', title='모의고사 2회 비밀',
                                          item_type='objective', answer_code='OK', is_hidden=True)
        self.student = User.objects.create_user('student', password='x')
        self.student.profile.user_type = 'medulab_member'
        self.student.profile.is_approved = True
        self.student.profile.onboarding_complete = True
        self.student.profile.save()
        self.boss = User.objects.create_user('boss', password='x', is_staff=True)


class HiddenItemTests(MockExamBase):
    def test_student_does_not_see_or_reach_hidden_item(self):
        self.client.force_login(self.student)
        res = self.client.get(reverse('chapter_detail', args=[self.chapter.id]))
        self.assertContains(res, '공개')
        self.assertNotContains(res, '비밀')
        self.assertNotContains(res, 'class="hide-btn"')
        self.assertEqual(self.client.get(reverse('item_page', args=[self.secret.id])).status_code, 404)
        res = self.client.post(reverse('grade_code'), {'item_id': self.secret.id, 'selected_option': 'OK'})
        self.assertEqual(res.status_code, 404)
        self.assertEqual(self.client.get(reverse('item_page', args=[self.open.id])).status_code, 200)
        self.assertNotContains(self.client.get(reverse('course_curriculum_preview', args=[self.program.id])), '비밀')

    def test_progress_counts_public_items_only(self):
        UserProgress.objects.create(user=self.student, item=self.open, completed=True)
        self.client.force_login(self.student)
        res = self.client.get(reverse('course_home', args=[self.program.id]))
        self.assertEqual(res.context['chapters'][0].progress, 100)
        self.assertIn(self.program.id, get_completed_program_ids(self.student))

    def test_admin_sees_and_toggles(self):
        self.client.force_login(self.boss)
        page = reverse('chapter_detail', args=[self.chapter.id])
        res = self.client.get(page)
        self.assertContains(res, '비밀')
        self.assertContains(res, '🔒 비공개</span>', count=1)
        self.assertEqual(self.client.get(reverse('item_page', args=[self.secret.id])).status_code, 200)
        url = reverse('item_toggle_visibility', args=[self.open.id])
        self.assertRedirects(self.client.post(url), page)
        self.open.refresh_from_db()
        self.assertTrue(self.open.is_hidden)
        self.client.post(url)
        self.open.refresh_from_db()
        self.assertFalse(self.open.is_hidden)

    def test_student_cannot_toggle(self):
        self.client.force_login(self.student)
        self.client.post(reverse('item_toggle_visibility', args=[self.open.id]))
        self.open.refresh_from_db()
        self.assertFalse(self.open.is_hidden)


class Mock08CommandTests(MockExamBase):
    def test_adds_exam_once_and_shortens_description(self):
        for _ in range(2):
            call_command('add_aice_junior_mock_08', chapter=self.chapter.id, verbosity=0, stdout=__import__('io').StringIO())
        item = Item.objects.get(key='junior_07_mock08')
        self.assertEqual((item.number, item.is_hidden), (3, False))
        self.assertEqual(item.explain_html.count('data-qid='), 13)
        self.chapter.refresh_from_db()
        self.assertNotIn('1회', self.chapter.content)
        self.client.force_login(self.student)
        res = self.client.get(reverse('item_page', args=[item.id]) + '?sheet=1')
        self.assertTemplateUsed(res, 'learning_program/item_page_aice_sheet.html')

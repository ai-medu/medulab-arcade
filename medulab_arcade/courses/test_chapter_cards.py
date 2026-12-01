from django.test import TestCase
from django.urls import reverse

from courses.models import Chapter, Item, LearningProgram
from courses.views import exam_card_title


class ChapterCardTitleTests(TestCase):
    def test_mock_exam_title_breaks_after_round(self):
        for title in ('모의고사 1회 중고 모바일기기 가격 예측 (회귀)', '모의고사 1회중고 모바일기기 가격 예측 (회귀)'):
            self.assertEqual(exam_card_title(title), '모의고사 1회\n중고 모바일기기 가격 예측 (회귀)')

    def test_other_titles_are_unchanged(self):
        for title in ('모의고사 1회', '리스트 회전', '실전 B-12: 회문 판별', '[모의3-9] 회문 검사 함수'):
            self.assertEqual(exam_card_title(title), title)

    def test_chapter_page_shows_two_lines(self):
        chapter = Chapter.objects.create(program=LearningProgram.objects.create(name='시험 과정'), number=7, title='모의고사')
        Item.objects.create(chapter=chapter, number=1, key='m1', title='모의고사 2회 쌀 종류 예측 (분류)', item_type='objective')
        res = self.client.get(reverse('chapter_detail', args=[chapter.id]))
        self.assertContains(res, '모의고사 2회\n쌀 종류 예측 (분류)')

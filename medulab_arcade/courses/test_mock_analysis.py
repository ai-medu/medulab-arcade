import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from courses import mock_analysis
from courses.mock_exam import grade
from courses.models import Chapter, Item, LearningProgram, LectureCode, LectureGuest, MockExamResult


def card(qid, qtype, title, extra='', **attrs):
    a = ''.join(f' data-{k}="{v}"' for k, v in attrs.items())
    return (f'<div class="jz-card" data-qid="{qid}" data-qtype="{qtype}"{a}><div class="jz-quiz-title">{title}</div>'
            f'{extra}</div>')


OPTIONS = ''.join(f'<button type="button" class="jz-opt" data-idx="{i}">{t}</button>'
                  for i, t in enumerate(['brand', 'used_price', 'release_year']))
EXPLAIN = ''.join([
    card('q1', 'mcq', '[문제1] 문제 정의 · 20점 종속변수와 문제 유형을 고르시오.', OPTIONS, correct='1'),
    card('q2', 'num', '[문제2] 기초정보 ① · 20점 평균(mean)을 구하시오. [데이터 분석/기초정보분석]', answer='41.68', tol='0.01'),
    card('q3', 'num', '[문제3] 시각화 ① · 20점 박스차트의 중앙값을 쓰시오.', answer='34', tol='0.5'),
    card('q4', 'num', '[문제4] 데이터 가공 · 20점 Standard Scaler를 적용한 최댓값은?', answer='4.1', tol='0.05'),
    card('q5', 'range', '[문제5] AI 모델 학습 · 20점 딥러닝 모델의 MSE를 쓰시오.', min='0.1', max='0.5'),
])
GOOD = {'q1': '1', 'q2': '41.68', 'q3': '34', 'q4': '4.1', 'q5': '0.3'}


class ClassifyTests(SimpleTestCase):
    def test_catalog_reads_numbers_skills_points_and_answers(self):
        cat = mock_analysis.catalog(EXPLAIN)
        self.assertEqual([c['number'] for c in cat], [1, 2, 3, 4, 5])
        self.assertEqual([c['skill'] for c in cat],
                         ['문제 정의', '기초 정보 분석', '시각화 분석', '데이터 가공', '모델 학습'])
        self.assertEqual([c['points'] for c in cat], [20] * 5)
        self.assertEqual(cat[0]['answer'], 'used_price')                 # 객관식은 보기 글자로 보여 준다
        self.assertEqual(cat[1]['answer'], '41.68 (±0.01)')
        self.assertEqual(cat[4]['answer'], '0.1 ~ 0.5 사이')
        self.assertNotIn('20점', cat[1]['text'])

    def test_old_style_titles_are_classified_by_keywords(self):
        cases = {
            '종속변수(output 칼럼)란 독립변수를 바탕으로 예측하는 대상이에요. 이 과제에 필요한 종속변수는?': '문제 정의',
            '데이터의 전체 개수(observation)를 적어 보세요.': '기초 정보 분석',
            '4G 휴대폰의 구매 가격 계급구간 중 분포차트 빈도수가 가장 높은 구간은?': '시각화 분석',
            '결측값을 처리(숫자형은 중위수)한 뒤 대체하는 값은?': '데이터 가공',
            '구매 가격을 Standard Scaler로 변환했을 때 최댓값은?': '데이터 가공',
            '딥러닝 모델을 학습하고 해당 모델의 MSE를 작성하시오.': '모델 학습',
            '학습한 딥러닝 모델에서 가격을 결정하는 데 가장 중요한 요소는?': '모델 활용·해석',
        }
        for text, skill in cases.items():
            self.assertEqual(mock_analysis.classify('', text), skill, text)


class AnalysisViewTests(TestCase):
    def setUp(self):
        self.program = LearningProgram.objects.create(name='AICE Junior 대비')
        chapter = Chapter.objects.create(program=self.program, number=1, title='모의고사')
        self.item = Item.objects.create(chapter=chapter, number=1, key='m1', title='모의고사 1회 중고폰',
                                        item_type='objective', explain_html=EXPLAIN, requires_coding=False)
        now = timezone.now()
        self.lecture = LectureCode.objects.create(code='이리공업고 1조', code_key='이리공업고1조', program=self.program,
                                                  start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1))
        self.admin = User.objects.create_user('adm', password='x', is_staff=True)
        self.students = {}
        # 점수: 100, 80, 60(q5·q3 틀림? 아래 answers 참고), 40, 미제출
        plans = {
            '2101': ('김가나', {}),                                       # 100점
            '2102': ('이다라', {'q5': '9'}),                              # 80점
            '2103': ('박마바', {'q4': '0', 'q5': '9'}),                   # 60점
            '2104': ('최사아', {'q2': '1', 'q3': '1', 'q5': '9'}),        # 40점
            '2105': ('정자차', None),                                     # 미제출
        }
        for no, (name, wrong) in plans.items():
            u = User.objects.create_user('s' + no, password='x')
            LectureGuest.objects.create(lecture=self.lecture, user=u, name=f'{no} {name}', name_key=f'{no}{name}')
            self.students[no] = u
            if wrong is None:
                continue
            answers = dict(GOOD, **wrong)
            score, correct, total, detail = grade(EXPLAIN, answers)
            MockExamResult.objects.create(user=u, item=self.item, score=score, correct=correct, total=total, detail=detail)
        self.url = reverse('lecture_mock_analysis', args=[self.lecture.id, self.item.id])

    def test_summary_numbers(self):
        data = mock_analysis.analyze(self.lecture, self.item)
        s = data['summary']
        self.assertEqual((s['entered'], s['submitted'], s['passed'], s['near'], s['low']), (5, 4, 2, 1, 1))
        self.assertEqual(s['average'], 70.0)
        self.assertEqual([g.name for g in s['missing']], ['2105 정자차'])
        self.assertEqual(s['pass_rate'], 50)

    def test_question_stats_and_wrong_answers(self):
        rows = {r['number']: r for r in mock_analysis.analyze(self.lecture, self.item)['questions']}
        self.assertEqual((rows[5]['wrong'], rows[5]['rate']), (3, 25))
        self.assertEqual(rows[5]['top_wrong'], [('9', 3)])
        self.assertEqual(rows[1]['wrong'], 0)
        self.assertEqual(rows[4]['top_wrong'], [('0', 1)])
        self.assertEqual(rows[5]['wrong_names'], ['2102 이다라', '2103 박마바', '2104 최사아'])
        # 60~79점인 박마바(60점)가 q4 또는 q5를 맞히면 80점이 되므로 두 문항 모두 '합격 도움' 1명
        self.assertEqual((rows[4]['near_gain'], rows[5]['near_gain']), (1, 1))

    def test_students_sorted_with_missed_questions_and_status(self):
        students = mock_analysis.analyze(self.lecture, self.item)['students']
        self.assertEqual([s['score'] for s in students], [100, 80, 60, 40])
        self.assertEqual([s['status'] for s in students], ['pass', 'pass', 'near', 'low'])
        self.assertEqual(students[3]['missed'], [2, 3, 5])
        self.assertEqual(students[2]['gap'], 20)

    def test_skill_rates_and_help_messages(self):
        data = mock_analysis.analyze(self.lecture, self.item)
        skills = {s['name']: s for s in data['skills']}
        self.assertEqual(skills['모델 학습']['rate'], 25)
        titles = ' '.join(h['title'] for h in data['help'])
        self.assertIn('합격선(80점) 바로 아래 학생 1명', titles)
        self.assertIn('가장 약한 영역 : 모델 학습', titles)
        self.assertIn('60점 미만 학생 1명', titles)
        self.assertIn('아직 제출하지 않은 학생 1명', titles)

    def test_latest_attempt_is_used(self):
        u = self.students['2104']
        score, correct, total, detail = grade(EXPLAIN, GOOD)
        MockExamResult.objects.create(user=u, item=self.item, score=score, correct=correct, total=total, detail=detail)
        s = mock_analysis.analyze(self.lecture, self.item)['summary']
        self.assertEqual((s['passed'], s['low']), (3, 0))

    def test_page_renders_for_admin_with_clickable_column_headers(self):
        self.client.force_login(self.admin)
        page = self.client.get(self.url)
        self.assertContains(page, '이렇게 도와주면 합격이 늘어나요')
        self.assertContains(page, '영역별 정답률')
        self.assertContains(page, '2101')
        self.assertContains(page, '보충 필요')
        self.assertContains(page, '미제출')
        detail = self.client.get(reverse('lecture_code_detail', args=[self.lecture.id]))
        self.assertContains(detail, 'href="%s"' % self.url)
        self.assertContains(detail, '문항별 분석')

    def test_teacher_access_only_for_assigned_code(self):
        t = User.objects.create_user('강사', password='x')
        t.profile.user_type, t.profile.is_approved = 'teacher', True
        t.profile.save()
        self.client.force_login(t)
        self.assertRedirects(self.client.get(self.url), reverse('home'), fetch_redirect_response=False)
        self.lecture.teachers.add(t)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_anonymous_student_and_other_items_are_blocked(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.students['2101'])
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.admin)
        other = Item.objects.create(chapter=self.item.chapter, number=2, key='x', title='일반 문항')
        res = self.client.get(reverse('lecture_mock_analysis', args=[self.lecture.id, other.id]))
        self.assertEqual(res.status_code, 404)

    def test_empty_submissions_page_does_not_crash(self):
        MockExamResult.objects.all().delete()
        self.client.force_login(self.admin)
        page = self.client.get(self.url)
        self.assertContains(page, '아직 제출한 학생이 없어요')

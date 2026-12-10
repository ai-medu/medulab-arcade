import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from courses import mock_exam
from courses.lecture import normalize
from courses.models import Chapter, Item, LearningProgram, LectureCode, LectureGuest, MockExamClose, MockExamResult


def card(qid, qtype, title, **attrs):
    extra = ''.join(f' data-{k}="{v}"' for k, v in attrs.items())
    return (f'<div class="jz-card" data-qid="{qid}" data-qtype="{qtype}"{extra}>'
            f'<div class="jz-quiz-title">{title}</div></div>')


EXPLAIN = ''.join([
    card('q1', 'mcq', '[문제1] 객관식 · 10점', correct='1'),
    card('q2', 'num', '[문제2] 숫자 · 20점', answer='41.68', tol='0.01'),
    card('q3', 'text', '[문제3] 글 · 20점', answer='b+158'),
    card('q4', 'text', '[문제4] 글 · 20점', answer='monthly_fee+-0.078|monthly_fee+0.078'),
    card('q5', 'lt', '[문제5] 미만 · 10점', answer='5'),
    card('q6', 'gt', '[문제6] 초과 · 20점', answer='0.8889'),
])


class ScoringTests(SimpleTestCase):
    def test_all_correct(self):
        answers = {'q1': '1', 'q2': '41,68'.replace(',', '.'), 'q3': 'B, 158', 'q4': 'monthly_fee 0.078',
                   'q5': '3', 'q6': '0.9'}
        self.assertEqual(mock_exam.grade(EXPLAIN, answers)[:3], (100, 6, 6))

    def test_each_rule_and_weights(self):
        score, correct, total, detail = mock_exam.grade(EXPLAIN, {
            'q1': '0', 'q2': '41.70', 'q3': 'b', 'q4': 'monthly_fee', 'q5': '5', 'q6': '1.2'})
        self.assertEqual((score, correct, total), (0, 0, 6))
        self.assertEqual(mock_exam.grade(EXPLAIN, {'q1': '1'})[0], 10)
        self.assertEqual(mock_exam.grade(EXPLAIN, {'q2': '41.69'})[0], 20)
        self.assertEqual(mock_exam.grade(EXPLAIN, {'q5': '-1'})[0], 0)
        self.assertEqual(mock_exam.grade(EXPLAIN, {'q6': '0.8889'})[0], 0)   # 초과: 같으면 오답
        self.assertEqual(mock_exam.grade(EXPLAIN, {})[0], 0)

    def test_equal_points_when_titles_have_none(self):
        html = card('q1', 'mcq', '문제', correct='0') + card('q2', 'mcq', '문제', correct='0')
        self.assertEqual(mock_exam.grade(html, {'q1': '0'})[0], 50)


class RangeAndPickTests(SimpleTestCase):
    HTML = ''.join([
        card('q1', 'range', '[문제1] 범위 · 50점', min='52', max='72'),
        card('q2', 'pick', '[문제2] 고르기 · 50점', allowed='genre|distributor|runtime|rating', count='3'),
    ])

    def test_range_is_inclusive(self):
        for value, ok in (('52', True), ('72.0', True), ('60.5', True), ('51.99', False), ('72.01', False), ('', False)):
            self.assertEqual(mock_exam.grade(self.HTML, {'q1': value})[1], 1 if ok else 0, value)

    def test_pick_needs_exact_count_unique_allowed_names(self):
        for value, ok in (('genre, runtime, rating', True), ('Genre_IM runtime Rating', True),
                          ('genre, runtime', False), ('genre, genre, runtime', False),
                          ('genre, runtime, rating, distributor', False), ('genre, runtime, screens', False)):
            self.assertEqual(mock_exam.grade(self.HTML, {'q2': value})[1], 1 if ok else 0, value)

    def test_unknown_or_broken_question_is_wrong_not_an_error(self):
        html = card('q1', 'mystery', '[문제1] · 10점') + card('q2', 'num', '[문제2] · 10점')
        self.assertEqual(mock_exam.grade(html, {'q1': '1', 'q2': '1'})[:3], (0, 0, 2))


class MockViewTests(TestCase):
    def setUp(self):
        self.program = LearningProgram.objects.create(name='AICE Junior 대비')
        self.chapter = Chapter.objects.create(program=self.program, number=1, title='모의고사')
        self.items = [Item.objects.create(chapter=self.chapter, number=i, key=f'm{i}', item_type='objective',
                                          title=f'모의고사 {i}회 주제{i}', explain_html=EXPLAIN,
                                          requires_coding=False) for i in range(1, 5)]
        self.admin = User.objects.create_user('adm', password='x', is_staff=True)

    def test_reorder_renames_and_renumbers(self):
        self.client.force_login(self.admin)
        a, b, c, d = self.items
        res = self.client.post(reverse('chapter_reorder', args=[self.chapter.id]),
                               {'ids': [a.id, d.id, b.id, c.id]})
        self.assertEqual(res.status_code, 200)
        for it in (a, b, c, d):
            it.refresh_from_db()
        self.assertEqual([(i.number, i.title) for i in (a, d, b, c)],
                         [(1, '모의고사 1회 주제1'), (2, '모의고사 2회 주제4'),
                          (3, '모의고사 3회 주제2'), (4, '모의고사 4회 주제3')])
        self.assertEqual([x['number'] for x in res.json()['items']], [1, 2, 3, 4])

    def test_reorder_rejects_bad_lists_and_non_staff(self):
        url = reverse('chapter_reorder', args=[self.chapter.id])
        self.client.force_login(self.admin)
        ids = [i.id for i in self.items]
        self.assertEqual(self.client.post(url, {'ids': ids[:-1]}).status_code, 409)
        self.assertEqual(self.client.post(url, {'ids': ids + [ids[0]]}).status_code, 409)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(User.objects.create_user('stu', password='x'))
        self.assertNotEqual(self.client.post(url, {'ids': ids}).status_code, 200)
        self.assertEqual(Item.objects.get(id=ids[0]).number, 1)

    def test_chapter_page_has_drag_handles_only_for_staff(self):
        url = reverse('chapter_detail', args=[self.chapter.id])
        self.assertNotContains(self.client.get(url), 'data-item-id')
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url), 'class="item-wrap sortable"', count=4)

    def test_submit_is_graded_on_the_server(self):
        user = User.objects.create_user('mem', password='x')
        user.profile.user_type, user.profile.is_approved = 'medulab_member', True
        user.profile.save()
        self.client.force_login(user)
        item = self.items[0]
        answers = {'q1': '1', 'q2': '41.68', 'q3': 'b 158', 'q4': 'x', 'q5': '9', 'q6': '0.95',
                   'score': '100'}
        res = self.client.post(reverse('mock_submit'), {'item_id': item.id, 'answers': json.dumps(answers)})
        self.assertEqual(res.json(), {'ok': True, 'score': 70, 'correct': 4, 'total': 6, 'recorded': True})
        self.assertEqual(MockExamResult.objects.get().detail[3]['ok'], False)
        # 정회원은 종료·닫힘과 상관없이 제출할 때마다 남는다
        self.client.post(reverse('mock_submit'), {'item_id': item.id, 'end': '1'})
        again = self.client.post(reverse('mock_submit'), {'item_id': item.id, 'answers': json.dumps(answers)})
        self.assertTrue(again.json()['recorded'])
        self.assertEqual(MockExamResult.objects.count(), 2)
        MockExamResult.objects.exclude(pk=MockExamResult.objects.first().pk).delete()
        bad = self.client.post(reverse('mock_submit'), {'item_id': item.id, 'answers': 'not json'})
        self.assertEqual(bad.status_code, 400)

    def test_lecture_scores_page_and_csv(self):
        now = timezone.now()
        code = LectureCode.objects.create(code='이리공업고 4반', code_key='이리공업고4반', program=self.program,
                                          start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1))
        self.items[0].audience = ',lecture_guest,'
        self.items[0].save()
        self.items[1].is_hidden = True
        self.items[1].save()
        self.client.post(reverse('lecture_enter'), {'code': '이리공업고4반', 'student_no': '2411', 'name': '김하나'})
        self.assertEqual(self.client.get(reverse('item_page', args=[self.items[0].id])).status_code, 200)
        self.assertEqual(self.client.get(reverse('item_page', args=[self.items[1].id])).status_code, 404)
        answers = json.dumps({'q1': '1', 'q2': '41.68'})
        url = reverse('mock_submit')
        item_id = self.items[0].id
        # 특강 학생은 답안을 낼 때마다 점수가 남는다
        self.assertTrue(self.client.post(url, {'item_id': item_id, 'answers': answers}).json()['recorded'])
        self.assertTrue(self.client.post(url, {'item_id': item_id, 'answers': answers}).json()['recorded'])
        self.assertEqual(MockExamResult.objects.count(), 2)
        # [종료]를 누르거나 창이 닫히면(end=1) 그 뒤로는 남기지 않는다 (처음 실행한 때만 기록)
        self.client.post(url, {'item_id': item_id, 'end': '1'})
        self.assertFalse(self.client.post(url, {'item_id': item_id, 'answers': answers}).json()['recorded'])
        self.assertEqual(MockExamResult.objects.count(), 2)
        # 새로고침처럼 바로 다시 열면(resume) 같은 시험으로 이어 가고, 한참 뒤에는 이어 가지 않는다
        self.client.post(url, {'item_id': item_id, 'resume': '1'})
        self.assertTrue(self.client.post(url, {'item_id': item_id, 'answers': answers}).json()['recorded'])
        self.assertEqual(MockExamResult.objects.count(), 3)
        self.client.post(url, {'item_id': item_id, 'end': '1'})
        MockExamClose.objects.update(closed_at=timezone.now() - timedelta(minutes=5))
        self.client.post(url, {'item_id': item_id, 'resume': '1'})
        self.assertFalse(self.client.post(url, {'item_id': item_id, 'answers': answers}).json()['recorded'])
        MockExamResult.objects.exclude(pk=MockExamResult.objects.first().pk).delete()   # 아래 점수표 확인용으로 1건만 남긴다
        self.assertEqual(self.client.post(reverse('mock_submit'), {
            'item_id': self.items[1].id, 'answers': '{}'}).status_code, 404)   # 공개되지 않은 항목
        self.client.logout()
        self.client.force_login(self.admin)
        page = self.client.get(reverse('lecture_code_detail', args=[code.id]))
        self.assertContains(page, '<td>2411</td>')
        self.assertContains(page, '>30<')            # q1 10점 + q2 20점 = 30점
        self.assertContains(page, '1회')
        csv = self.client.get(reverse('lecture_code_scores_csv', args=[code.id])).content.decode('utf-8-sig')
        self.assertIn('2411,김하나', csv)
        self.assertIn('1회 점수', csv)
        self.assertIn(',30,', csv)

    def test_staff_can_fix_or_delete_a_wrong_entry(self):
        now = timezone.now()
        code = LectureCode.objects.create(code='이리공업고 5반', code_key='이리공업고5반', program=self.program,
                                          start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1))
        for no, name in (('2411', '김하나'), ('2412', '박둘')):
            self.client.post(reverse('lecture_enter'), {'code': '이리공업고5반', 'student_no': no, 'name': name})
            self.client.logout()
        one, two = LectureGuest.objects.order_by('id')
        url = reverse('lecture_code_detail', args=[code.id])
        # 학생·일반 회원은 고칠 수 없다
        self.client.force_login(User.objects.create_user('stu2', password='x'))
        self.client.post(url, {'action': 'delete_guest', 'guest_id': one.id})
        self.assertEqual(LectureGuest.objects.count(), 2)
        self.client.force_login(self.admin)
        # 이름 고치기 (이미 있는 학생과 겹치면 막는다)
        self.client.post(url, {'action': 'edit_guest', 'guest_id': one.id, 'student_no': '2412', 'name': '박둘'})
        one.refresh_from_db()
        self.assertEqual(one.name, '2411 김하나')
        self.client.post(url, {'action': 'edit_guest', 'guest_id': one.id, 'student_no': '2413', 'name': '김하나'})
        one.refresh_from_db()
        self.assertEqual((one.name, one.user.first_name, one.user.profile.real_name), ('2413 김하나',) * 3)
        self.assertEqual(one.name_key, normalize('2413 김하나'))
        # 지우기 : 학생 계정과 점수 기록이 함께 지워진다
        MockExamResult.objects.create(user=two.user, item=self.items[0], score=50, correct=1, total=2, detail=[])
        self.client.post(url, {'action': 'delete_guest', 'guest_id': two.id})
        self.assertEqual([g.id for g in LectureGuest.objects.all()], [one.id])
        self.assertFalse(User.objects.filter(username=two.user.username).exists())
        self.assertEqual(MockExamResult.objects.count(), 0)
        # 관리자 계정은 이 화면으로 지울 수 없다
        LectureGuest.objects.create(lecture=code, user=self.admin, name='2499 관리자', name_key='2499관리자')
        self.client.post(url, {'action': 'delete_guest', 'guest_id': LectureGuest.objects.get(user=self.admin).id})
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())

    def test_schedule_image_upload_and_button(self):
        import io
        import tempfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from PIL import Image
        now = timezone.now()
        code = LectureCode.objects.create(code='이리공업고 6반', code_key='이리공업고6반', program=self.program,
                                          start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1))
        url = reverse('lecture_code_detail', args=[code.id])
        buf = io.BytesIO()
        Image.new('RGB', (160, 90), '#123456').save(buf, 'PNG')
        png = buf.getvalue()
        with tempfile.TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp):
            self.client.force_login(self.admin)
            self.assertContains(self.client.get(url), 'id="ldSchedUp"')            # 관리자는 이미지가 없어도 올릴 수 있다
            self.assertNotContains(self.client.get(url), 'id="ldSchedDel"')
            bad = self.client.post(url, {'action': 'schedule_upload',
                                         'schedule_image': SimpleUploadedFile('x.png', b'not an image')})
            code.refresh_from_db()
            self.assertFalse(code.schedule_image)
            self.client.post(url, {'action': 'schedule_upload',
                                   'schedule_image': SimpleUploadedFile('a.png', png, content_type='image/png')})
            code.refresh_from_db()
            self.assertTrue(code.schedule_image)
            page = self.client.get(url)
            self.assertContains(page, 'id="ldSchedBtn"')
            self.assertContains(page, code.schedule_image.url)
            # 담당 강사는 보기만 가능, 올리기·지우기는 관리자만
            teacher = User.objects.create_user('tea', password='x')
            teacher.profile.user_type, teacher.profile.is_approved = 'medulab_teacher', True
            teacher.profile.save()
            code.teachers.add(teacher)
            self.client.force_login(teacher)
            tp = self.client.get(url)
            self.assertContains(tp, 'id="ldSchedBtn"')
            self.assertNotContains(tp, 'id="ldSchedUp"')              # 강사에게는 올리기·삭제 버튼이 없다
            self.assertNotContains(tp, 'id="ldSchedDel"')
            self.client.post(url, {'action': 'schedule_remove'})
            code.refresh_from_db()
            self.assertTrue(code.schedule_image)
            self.client.force_login(self.admin)
            self.client.post(url, {'action': 'schedule_remove'})
            code.refresh_from_db()
            self.assertFalse(code.schedule_image)

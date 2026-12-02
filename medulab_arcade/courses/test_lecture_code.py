from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from courses.models import Chapter, Item, LearningProgram, LectureCode, LectureGuest, UserProgress


class LectureCodeTests(TestCase):
    """특강 입장 코드 : 정해진 시간에 정해진 과정만 회원가입 없이 연다"""

    def setUp(self):
        cache.clear()
        self.program = LearningProgram.objects.create(name='AICE Junior 대비')
        self.other = LearningProgram.objects.create(name='AICE 다른 과정')
        self.chapter = Chapter.objects.create(program=self.program, number=1, title='모의고사')
        self.item = Item.objects.create(chapter=self.chapter, number=1, title='문항', item_type='objective',
                                        answer_code='OK', requires_coding=False)
        other_ch = Chapter.objects.create(program=self.other, number=1, title='다른')
        self.other_item = Item.objects.create(chapter=other_ch, number=1, title='다른 문항', item_type='objective',
                                              answer_code='OK')
        now = timezone.now()
        self.code = LectureCode.objects.create(
            code='이리공업고 1조', code_key='이리공업고1조', program=self.program,
            start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1), max_guests=2)

    def enter(self, code='이리공업고1조', name='홍길동', client=None, no='2101'):
        return (client or self.client).post(reverse('lecture_enter'),
                                            {'code': code, 'student_no': no, 'name': name})

    def test_entry_url_and_page(self):
        self.assertEqual(reverse('lecture_enter'), '/lecture/')
        self.assertContains(self.client.get('/lecture/'), '특강 입장')

    def test_guest_can_learn_the_program(self):
        res = self.enter(code=' 이리공업고  1조 ')
        self.assertRedirects(res, reverse('course_home', args=[self.program.id]), fetch_redirect_response=False)
        for url in (reverse('course_home', args=[self.program.id]),
                    reverse('chapter_detail', args=[self.chapter.id]),
                    reverse('item_page', args=[self.item.id])):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        res = self.client.post(reverse('grade_code'), {'item_id': self.item.id, 'selected_option': 'OK'})
        self.assertTrue(res.json()['is_correct'])
        self.assertTrue(UserProgress.objects.get(user__lecture_guest__lecture=self.code, item=self.item).completed)

    def test_guest_account_has_no_password_and_is_reused(self):
        self.enter()
        self.client.logout()
        self.enter(no=' 2101 ', name=' 홍길동 ')
        self.assertEqual(LectureGuest.objects.count(), 1)
        guest = LectureGuest.objects.get()
        self.assertFalse(guest.user.has_usable_password())
        self.assertFalse(guest.user.profile.can_learn)
        self.assertEqual((guest.student_no, guest.student_name), ('2101', '홍길동'))

    def test_student_number_must_be_grade_class_number(self):
        for no in ('', '211', '21011', '20101', '2001', '2100', '7101', '21a1'):
            self.assertContains(self.enter(no=no), '숫자 4자리', msg_prefix=no)
        self.assertEqual(LectureGuest.objects.count(), 0)
        self.assertContains(self.enter(name='김'), '이름을 2~20자')
        self.assertEqual(self.enter(no='2636').status_code, 302)

    def test_guest_is_blocked_outside_the_program(self):
        self.enter()
        home = reverse('course_home', args=[self.program.id])
        for url in (reverse('item_page', args=[self.other_item.id]),
                    reverse('course_home', args=[self.other.id]), reverse('home'), reverse('profile')):
            self.assertRedirects(self.client.get(url), home, fetch_redirect_response=False)
        res = self.client.post(reverse('grade_code'), {'item_id': self.other_item.id, 'selected_option': 'OK'})
        self.assertEqual(res.status_code, 403)

    def test_cannot_enter_before_after_or_when_off(self):
        now = timezone.now()
        for change in ({'start_at': now + timedelta(minutes=5)},
                       {'start_at': now - timedelta(hours=2), 'end_at': now - timedelta(hours=1)},
                       {'is_active': False}):
            LectureCode.objects.filter(pk=self.code.pk).update(
                start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1), is_active=True)
            LectureCode.objects.filter(pk=self.code.pk).update(**change)
            self.assertEqual(self.enter().status_code, 200)
            self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(LectureGuest.objects.count(), 0)

    def test_logged_out_when_time_ends(self):
        self.enter()
        LectureCode.objects.filter(pk=self.code.pk).update(end_at=timezone.now() - timedelta(seconds=1))
        res = self.client.get(reverse('item_page', args=[self.item.id]))
        self.assertRedirects(res, reverse('lecture_enter'), fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_wrong_code_and_capacity(self):
        self.assertContains(self.enter(code='없는코드'), '입장 코드가 맞지 않아요')
        for i in range(2):
            self.client.logout()
            self.assertEqual(self.enter(name=f'학생{i}').status_code, 302)
        self.client.logout()
        self.assertContains(self.enter(name='세번째'), '정원이 가득')

    def test_normal_member_is_not_restricted(self):
        user = User.objects.create_user('mem', password='x')
        user.profile.user_type = 'medulab_member'
        user.profile.is_approved = True
        user.profile.save()
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse('item_page', args=[self.other_item.id])).status_code, 200)

    def test_staff_creates_codes_and_sees_students(self):
        admin = User.objects.create_user('adm', password='x', is_staff=True)
        self.client.force_login(admin)
        res = self.client.post(reverse('lecture_code_list'), {
            'action': 'create', 'program': self.program.id, 'name': '새학교', 'count': 6, 'unit': '반',
            'start_at': '2026-12-10T09:00', 'end_at': '2026-12-10T16:00', 'max_guests': 25})
        self.assertEqual(res.status_code, 302)
        made = LectureCode.objects.filter(code__startswith='새학교').order_by('id')
        self.assertEqual([c.code for c in made], [f'새학교 {i}반' for i in range(1, 7)])
        self.assertEqual(timezone.localtime(made[0].start_at).hour, 9)
        ids = [c.id for c in made]
        self.client.post(reverse('lecture_code_list'), {'action': 'off', 'ids': ids})
        self.assertFalse(LectureCode.objects.filter(id__in=ids, is_active=True).exists())
        self.client.post(reverse('lecture_code_list'), {
            'action': 'window', 'ids': ids, 'bulk-start_at': '2026-12-11T10:00', 'bulk-end_at': '2026-12-11T12:00'})
        self.assertEqual(timezone.localtime(LectureCode.objects.get(id=ids[0]).start_at).day, 11)
        student = self.client_class()
        self.enter(client=student)
        self.client.post(reverse('lecture_code_list'), {'action': 'delete', 'ids': ids + [self.code.id]})
        self.assertEqual(list(LectureCode.objects.values_list('id', flat=True)), [self.code.id])
        self.assertContains(self.client.get(reverse('lecture_code_detail', args=[self.code.id])), '<td>2101</td><td>홍길동</td>')
        self.assertNotContains(self.client.get(reverse('member_list')), '특강%d_' % self.code.id)

    def test_students_cannot_open_admin_pages(self):
        self.enter()
        self.assertEqual(self.client.get(reverse('lecture_code_list')).status_code, 302)


class LectureTeacherTests(TestCase):
    """코드별 담당 강사는 자신의 코드 점수표만 볼 수 있다"""

    def setUp(self):
        program = LearningProgram.objects.create(name='AICE Junior 대비')
        now = timezone.now()
        self.a = LectureCode.objects.create(code='이리공업고 1조', code_key='이리공업고1조', program=program,
                                            start_at=now, end_at=now + timedelta(hours=2))
        self.b = LectureCode.objects.create(code='이리공업고 2조', code_key='이리공업고2조', program=program,
                                            start_at=now, end_at=now + timedelta(hours=2))
        self.admin = User.objects.create_user('adm', password='x', is_staff=True)

    def user(self, name, user_type, approved=True):
        u = User.objects.create_user(name, password='x')
        u.profile.user_type, u.profile.is_approved, u.profile.real_name = user_type, approved, name
        u.profile.save()
        return u

    def test_teacher_sees_only_assigned_codes(self):
        t = self.user('강사1', 'teacher')
        self.a.teachers.add(t)
        self.client.force_login(t)
        res = self.client.get(reverse('lecture_code_list'))
        self.assertContains(res, '이리공업고 1조')
        self.assertNotContains(res, '이리공업고 2조')
        self.assertNotContains(res, '새 코드 만들기')
        self.assertContains(self.client.get(reverse('lecture_code_detail', args=[self.a.id])), '이리공업고 1조')
        self.assertEqual(self.client.get(reverse('lecture_code_scores_csv', args=[self.a.id])).status_code, 200)
        for name in ('lecture_code_detail', 'lecture_code_scores_csv'):
            self.assertRedirects(self.client.get(reverse(name, args=[self.b.id])), reverse('home'),
                                 fetch_redirect_response=False)

    def test_teacher_cannot_manage(self):
        t = self.user('강사1', 'medulab_teacher')
        self.a.teachers.add(t)
        self.client.force_login(t)
        res = self.client.post(reverse('lecture_code_list'), {'action': 'off', 'ids': [self.a.id]})
        self.assertEqual(res.status_code, 200)   # 목록만 보이고 변경은 되지 않는다
        self.a.refresh_from_db()
        self.assertTrue(self.a.is_active)

    def test_only_approved_teachers_and_not_students(self):
        pending = self.user('대기강사', 'medulab_teacher', approved=False)
        student = self.user('학생', 'medulab_member')
        for u in (pending, student):
            self.a.teachers.add(u)
            self.client.force_login(u)
            self.assertRedirects(self.client.get(reverse('lecture_code_detail', args=[self.a.id])),
                                 reverse('home'), fetch_redirect_response=False)

    def test_anonymous_and_lecture_guest_blocked(self):
        self.assertEqual(self.client.get(reverse('lecture_code_detail', args=[self.a.id])).status_code, 302)
        self.client.post(reverse('lecture_enter'), {'code': '이리공업고1조', 'student_no': '2101', 'name': '홍길동'})
        self.assertRedirects(self.client.get(reverse('lecture_code_detail', args=[self.a.id])),
                             reverse('course_home', args=[self.a.program_id]), fetch_redirect_response=False)

    def test_admin_assigns_and_removes_teacher(self):
        good = self.user('좋은강사', 'teacher')
        student = self.user('학생', 'medulab_member')
        self.client.force_login(self.admin)
        page = self.client.get(reverse('lecture_code_list'))
        self.assertContains(page, '좋은강사 (좋은강사)')
        self.assertNotContains(page, '학생 (학생)')
        url = reverse('lecture_code_list')
        self.client.post(url, {'action': 'add_teacher', 'ids': [self.a.id, self.b.id], 'teacher': good.id})
        self.assertEqual(set(good.lecture_codes_taught.all()), {self.a, self.b})
        self.client.post(url, {'action': 'add_teacher', 'ids': [self.a.id], 'teacher': student.id})
        self.assertFalse(student.lecture_codes_taught.exists())      # 학생은 강사로 배치할 수 없다
        self.client.post(url, {'action': 'remove_teacher', 'ids': [self.b.id], 'teacher': good.id})
        self.assertEqual(list(good.lecture_codes_taught.all()), [self.a])
        self.assertContains(self.client.get(reverse('lecture_code_detail', args=[self.a.id])), '좋은강사')

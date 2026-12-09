from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from courses.models import Chapter, Item, LearningProgram, LectureCode, LectureGuest, MockExamResult, UserProgress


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
        self.assertContains(self.client.get(reverse('lecture_code_detail', args=[self.code.id])), '<td>2101</td><td class="name">홍길동</td>')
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

    def test_assigned_teacher_opens_program_even_without_apply_permission(self):
        from .models import Chapter, CourseAccessSetting, Item
        CourseAccessSetting.objects.update_or_create(pk=1, defaults={'apply_types': ['medulab_member']})
        other = LearningProgram.objects.create(name='다른 과정')
        ch = Chapter.objects.create(program=self.a.program, number=1, title='모의고사')
        item = Item.objects.create(chapter=ch, number=1, title='모의 1')
        other_ch = Chapter.objects.create(program=other, number=1, title='x')
        other_item = Item.objects.create(chapter=other_ch, number=1, title='남의 문제')
        t = self.user('강사1', 'teacher')
        self.client.force_login(t)
        urls = [reverse('chapter_detail', args=[ch.id]), reverse('item_page', args=[item.id])]
        self.assertEqual(self.client.get(urls[1]).status_code, 302)      # 배정 전: 막힘
        self.a.teachers.add(t)
        for u in urls:
            self.assertEqual(self.client.get(u).status_code, 200, u)
        self.assertEqual(self.client.get(reverse('item_page', args=[other_item.id])).status_code, 302)

    def test_teacher_opens_lecture_only_items_of_assigned_program(self):
        from .models import Chapter, Item
        other = LearningProgram.objects.create(name='다른 과정')
        mine = Item.objects.create(chapter=Chapter.objects.create(program=self.a.program, number=1, title='모의고사'),
                                   number=1, title='모의 1', audience=',lecture_guest,')
        theirs = Item.objects.create(chapter=Chapter.objects.create(program=other, number=1, title='x'),
                                     number=1, title='남의 문제', audience=',lecture_guest,')
        t = self.user('강사1', 'medulab_teacher')
        self.client.force_login(t)
        self.assertEqual(self.client.get(reverse('item_page', args=[mine.id])).status_code, 404)  # 배정 전
        self.a.teachers.add(t)
        self.assertEqual(self.client.get(reverse('item_page', args=[mine.id])).status_code, 200)
        self.assertEqual(self.client.get(reverse('item_page', args=[theirs.id])).status_code, 404)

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

    def test_admin_sets_teachers_directly_from_the_list_row(self):
        one, two = self.user('강사하나', 'teacher'), self.user('강사둘', 'medulab_teacher')
        student = self.user('학생', 'medulab_member')
        self.client.force_login(self.admin)
        url = reverse('lecture_code_list')
        self.assertContains(self.client.get(url), '+ 강사 배정')
        self.client.post(url, {'action': 'set_teachers', 'id': self.a.id, 'teachers': [one.id, two.id, student.id]})
        self.assertEqual(set(self.a.teachers.all()), {one, two})        # 학생은 걸러진다
        self.client.post(url, {'action': 'set_teachers', 'id': self.a.id, 'teachers': [two.id]})
        self.assertEqual(list(self.a.teachers.all()), [two])
        self.client.post(url, {'action': 'set_teachers', 'id': self.a.id})
        self.assertFalse(self.a.teachers.exists())                       # 모두 풀면 비운다

    def test_detail_links_program_for_staff_and_assigned_teacher(self):
        t = self.user('링크강사', 'medulab_teacher')
        self.a.teachers.add(t)
        link = reverse('course_home', args=[self.a.program_id])
        for who in (self.admin, t):
            self.client.force_login(who)
            res = self.client.get(reverse('lecture_code_detail', args=[self.a.id]))
            self.assertContains(res, f'href="{link}"')
            self.assertContains(res, '메듀랩 클래스 바로가기')
        self.assertEqual(self.client.get(link).status_code, 200)         # 강사도 메듀랩 클래스에 들어갈 수 있다
        mine = self.client.get(reverse('lecture_code_list'))
        self.assertContains(mine, f'href="{link}"')
    def test_teacher_cannot_set_teachers(self):
        t = self.user('강사1', 'medulab_teacher')
        self.client.force_login(t)
        self.client.post(reverse('lecture_code_list'), {'action': 'set_teachers', 'id': self.a.id, 'teachers': [t.id]})
        self.assertFalse(self.a.teachers.exists())


class LectureCodeManageTests(TestCase):
    """코드 목록의 한 줄 버튼(켜기/끄기, 수정, 삭제)과 새 코드의 담당 강사"""

    def setUp(self):
        self.program = LearningProgram.objects.create(name='AICE Junior 대비')
        self.other = LearningProgram.objects.create(name='다른 과정')
        now = timezone.now()
        self.code = LectureCode.objects.create(code='이리공업고 1조', code_key='이리공업고1조', program=self.program,
                                               start_at=now, end_at=now + timedelta(hours=2))
        self.admin = User.objects.create_user('adm', password='x', is_staff=True)
        self.teacher = User.objects.create_user('강사', password='x')
        self.teacher.profile.user_type, self.teacher.profile.is_approved = 'teacher', True
        self.teacher.profile.real_name = '강사'
        self.teacher.profile.save()
        self.client.force_login(self.admin)
        self.url = reverse('lecture_code_list')

    def post(self, **data):
        return self.client.post(self.url, data)

    def test_create_with_teachers_assigns_them_to_every_new_code(self):
        res = self.post(action='create', program=self.program.id, name='새학교', count=3, unit='반',
                        start_at='2026-12-10T09:00', end_at='2026-12-10T16:00', max_guests=30,
                        teachers=[self.teacher.id])
        self.assertEqual(res.status_code, 302)
        made = LectureCode.objects.filter(code__startswith='새학교')
        self.assertEqual(made.count(), 3)
        for c in made:
            self.assertEqual(list(c.teachers.all()), [self.teacher])

    def test_end_is_filled_from_duration_when_left_empty(self):
        self.post(action='create', program=self.program.id, name='자동', count=1, unit='조', max_guests=30,
                  duration=1.5, start_at='2026-12-10T09:00', end_at='')
        made = LectureCode.objects.get(code='자동')
        self.assertEqual(timezone.localtime(made.end_at).strftime('%H:%M'), '10:30')
        res = self.post(action='create', program=self.program.id, name='실패', count=1, unit='조', max_guests=30,
                        duration='', start_at='2026-12-10T09:00', end_at='')
        self.assertContains(res, '종료 일시나 사용 시간을 적어 주세요')
        self.assertFalse(LectureCode.objects.filter(code='실패').exists())

    def test_default_max_guests_is_25_and_duration_has_no_upper_limit(self):
        page = self.client.get(self.url).content.decode()
        self.assertRegex(page, r'<input[^>]*name="max_guests"[^>]*value="25"')
        self.assertNotRegex(page, r'<input[^>]*name="duration"[^>]*max=')
        self.post(action='create', program=self.program.id, name='긴행사', count=1, unit='조', max_guests=25,
                  duration=100, start_at='2026-12-10T09:00', end_at='')       # 100시간도 가능
        made = LectureCode.objects.get(code='긴행사')
        self.assertEqual((made.end_at - made.start_at).total_seconds(), 100 * 3600)
        res = self.post(action='create', program=self.program.id, name='너무긴', count=1, unit='조', max_guests=25,
                        duration=1e12, start_at='2026-12-10T09:00', end_at='')
        self.assertEqual(res.status_code, 200)                                 # 오류 안내만 나오고 서버 오류는 없다
        self.assertContains(res, '사용 시간이 너무 길어요')

    def test_random_unit_makes_unique_four_digit_codes(self):
        self.post(action='create', program=self.program.id, name='메듀랩', count=5, unit='random', max_guests=30,
                  duration=1, start_at='2026-12-10T09:00', end_at='2026-12-10T10:00')
        codes = list(LectureCode.objects.filter(code__startswith='메듀랩 ').values_list('code', flat=True))
        self.assertEqual(len(codes), 5)
        self.assertEqual(len(set(codes)), 5)
        for c in codes:
            self.assertRegex(c, r'^메듀랩 \d{4}$')

    def test_create_modal_has_new_labels_fields_and_script(self):
        page = self.client.get(self.url).content.decode()
        self.assertIn('placeholder="예: 메듀랩"', page)
        self.assertIn('메듀랩 1조, 2조 …', page)
        self.assertNotIn('이리공업고 1조, 2조', page)
        self.assertIn('임의 숫자 4자리', page)
        self.assertNotIn('add_random', page)
        self.assertLess(page.index('for="id_max_guests"'), page.index('for="id_duration"'))
        self.assertLess(page.index('for="id_duration"'), page.index('for="id_start_at"'))
        self.assertIn('function fillEnd()', page)
        self.assertIn('사용 시간 (시간)', page)
        self.assertNotIn('사용 시간 (분)', page)
        self.assertRegex(page, r'<input[^>]*name="duration"[^>]*step="any"')   # 1.17처럼 나누어 떨어지지 않는 값도 허용

    def test_create_ignores_non_teacher_choices_and_reopens_modal_on_error(self):
        student = User.objects.create_user('학생', password='x')
        res = self.post(action='create', program=self.program.id, name='새학교', count=1, unit='조',
                        start_at='2026-12-10T09:00', end_at='2026-12-10T16:00', max_guests=30, teachers=[student.id])
        self.assertEqual(res.status_code, 200)               # 선택지에 없는 사람이라 오류
        self.assertContains(res, 'id="lcCreateModal"')
        self.assertContains(res, 'lc-modal show')            # 오류가 있으면 창이 열린 채로 다시 나온다
        self.assertFalse(LectureCode.objects.filter(code='새학교').exists())

    def test_page_has_create_button_modal_and_row_buttons(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'id="lcOpenCreate"')
        self.assertContains(page, '+ 새 코드 만들기')
        self.assertContains(page, 'value="toggle:%d"' % self.code.id)
        self.assertContains(page, 'value="delete:%d"' % self.code.id)
        self.assertContains(page, 'class="lc-mini lc-edit"')
        self.assertContains(page, '강사 (강사)')                # 모달의 담당 강사 선택지

    def test_row_toggle_flips_active(self):
        self.post(action='toggle:%d' % self.code.id)
        self.code.refresh_from_db()
        self.assertFalse(self.code.is_active)
        self.post(action='toggle:%d' % self.code.id)
        self.code.refresh_from_db()
        self.assertTrue(self.code.is_active)

    def test_row_delete_removes_unused_code(self):
        self.post(action='delete:%d' % self.code.id)
        self.assertFalse(LectureCode.objects.filter(pk=self.code.pk).exists())

    def test_row_delete_with_students_needs_the_code_to_be_closed_and_removes_their_records(self):
        now = timezone.now()
        used = LectureCode.objects.create(code='사용중', code_key='사용중', program=self.program,
                                          start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1))
        chapter = Chapter.objects.create(program=self.program, number=1, title='단원')
        item = Item.objects.create(chapter=chapter, number=1, key='k', title='문항', item_type='objective')
        member = User.objects.create_user('정회원', password='x')
        self.client.logout()
        self.client.post(reverse('lecture_enter'), {'code': '사용중', 'student_no': '2101', 'name': '홍길동'})
        guest_user = User.objects.get(lecture_guest__lecture=used)
        MockExamResult.objects.create(user=guest_user, item=item, score=70, correct=9, total=13)
        self.client.force_login(self.admin)
        self.post(action='delete:%d' % used.id)                           # 이용 중이라 막힌다
        self.assertTrue(LectureCode.objects.filter(pk=used.pk).exists())
        self.assertContains(self.client.get(self.url), '이용 중이라 지울 수 없어요')
        self.post(action='toggle:%d' % used.id)                           # 끄고 나면 지울 수 있다
        res = self.post(action='delete:%d' % used.id)
        self.assertFalse(LectureCode.objects.filter(pk=used.pk).exists())
        self.assertFalse(User.objects.filter(pk=guest_user.pk).exists())
        self.assertFalse(MockExamResult.objects.exists())
        self.assertTrue(User.objects.filter(pk=member.pk).exists())       # 일반 회원은 그대로
        self.assertContains(self.client.get(self.url), '학생 1명의 기록도 함께 지웠어요')

    def test_ended_code_with_students_can_be_deleted_directly(self):
        now = timezone.now()
        ended = LectureCode.objects.create(code='끝난코드', code_key='끝난코드', program=self.program,
                                           start_at=now - timedelta(hours=3), end_at=now - timedelta(hours=1))
        user = User.objects.create_user('임시', password='x')
        LectureGuest.objects.create(lecture=ended, user=user, name='2101 홍길동', name_key='2101홍길동')
        self.post(action='delete:%d' % ended.id)
        self.assertFalse(LectureCode.objects.filter(pk=ended.pk).exists())
        self.assertFalse(User.objects.filter(pk=user.pk).exists())

    def test_modal_fields_are_ordered_program_max_guests_start_end(self):
        page = self.client.get(self.url).content.decode()
        for first, second in (('id_edit-program', 'id_edit-max_guests'), ('id_edit-max_guests', 'id_edit-start_at'),
                              ('id_edit-start_at', 'id_edit-end_at'), ('id_program', 'id_max_guests'),
                              ('id_max_guests', 'id_start_at'), ('id_start_at', 'id_end_at')):
            self.assertLess(page.index('for="%s"' % first), page.index('for="%s"' % second), (first, second))

    def test_edit_changes_every_field_and_teachers(self):
        self.code.teachers.add(self.teacher)
        res = self.post(**{'action': 'edit', 'id': self.code.id, 'edit-code': '이리공업고  2조',
                           'edit-program': self.other.id, 'edit-start_at': '2026-12-11T10:00',
                           'edit-end_at': '2026-12-11T12:30', 'edit-max_guests': 25})
        self.assertEqual(res.status_code, 302)
        self.code.refresh_from_db()
        self.assertEqual((self.code.code, self.code.code_key), ('이리공업고 2조', '이리공업고2조'))
        self.assertEqual(self.code.program, self.other)
        self.assertEqual(self.code.max_guests, 25)
        self.assertFalse(self.code.is_active)                 # 체크하지 않으면 끈다
        self.assertEqual(timezone.localtime(self.code.end_at).strftime('%H:%M'), '12:30')
        self.assertFalse(self.code.teachers.exists())          # 강사를 체크하지 않으면 해제된다

    def test_edit_rejects_duplicate_code_and_bad_times(self):
        now = timezone.now()
        LectureCode.objects.create(code='이미 있음', code_key='이미있음', program=self.program,
                                   start_at=now, end_at=now + timedelta(hours=1))
        base = {'action': 'edit', 'id': self.code.id, 'edit-program': self.program.id,
                'edit-start_at': '2026-12-11T10:00', 'edit-end_at': '2026-12-11T12:00', 'edit-max_guests': 25,
                'edit-is_active': 'on'}
        res = self.post(**dict(base, **{'edit-code': '이미 있음'}))
        self.assertContains(res, '이미 있는 코드예요')
        self.assertContains(res, 'lc-modal show')
        res = self.post(**dict(base, **{'edit-code': '새이름', 'edit-end_at': '2026-12-11T09:00'}))
        self.assertContains(res, '종료 일시는 시작 일시보다 뒤여야 해요')
        self.code.refresh_from_db()
        self.assertEqual(self.code.code, '이리공업고 1조')
        same = self.post(**dict(base, **{'edit-code': '이리공업고1조'}))     # 자기 자신과 같은 코드는 괜찮다
        self.assertEqual(same.status_code, 302)

    def test_bulk_panel_is_hidden_until_codes_are_checked_and_row_buttons_skip_validation(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'id="lcBulk" class="lc-bulk" hidden')
        self.assertContains(page, '<form method="post" novalidate>')       # 한 줄 버튼이 아래 필수 칸에 막히지 않는다

    def test_bulk_window_error_keeps_checked_codes_and_panel(self):
        now = timezone.now()
        other = LectureCode.objects.create(code='둘째', code_key='둘째', program=self.program,
                                           start_at=now, end_at=now + timedelta(hours=1))
        res = self.post(action='window', ids=[self.code.id, other.id])      # 시간을 비워서 보냄
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'data-keep="1"')
        self.assertContains(res, 'value="%d" checked' % self.code.id)
        self.assertContains(res, 'value="%d" checked' % other.id)

    def test_only_staff_can_use_row_actions(self):
        t = self.teacher
        self.client.force_login(t)
        self.post(action='toggle:%d' % self.code.id)
        self.post(action='delete:%d' % self.code.id)
        self.code.refresh_from_db()
        self.assertTrue(self.code.is_active)

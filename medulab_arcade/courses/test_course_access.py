from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from courses.models import Chapter, CourseAccessSetting, Item, LearningEnrollment, LearningProgram


class CourseAccessSettingTests(TestCase):
    """수강신청 권한 : 관리자가 정한 회원 유형만 신청하고 풀 수 있다"""

    def setUp(self):
        self.program = LearningProgram.objects.create(name='테스트 과정', is_active=True)
        chapter = Chapter.objects.create(program=self.program, number=1, title='단원')
        self.item = Item.objects.create(chapter=chapter, number=1, key='k', title='문항')
        self.admin = User.objects.create_user('adm', password='x', is_staff=True)

    def user(self, name, user_type, approved=True):
        u = User.objects.create_user(name, password='x')
        u.profile.user_type, u.profile.is_approved = user_type, approved
        u.profile.save()
        return u

    def apply(self, user):
        self.client.force_login(user)
        self.client.post(reverse('student_course_apply', args=[self.program.id]))
        return LearningEnrollment.objects.filter(user=user, program=self.program).exists()

    def test_default_keeps_members_and_teachers_only(self):
        self.assertTrue(self.apply(self.user('mem', 'medulab_member')))
        self.assertTrue(self.apply(self.user('tch', 'teacher')))
        self.assertFalse(self.apply(self.user('stu', 'student')))
        self.assertFalse(self.apply(self.user('gen', 'general')))
        self.assertFalse(self.apply(self.user('pend', 'medulab_member', approved=False)))

    def test_admin_can_open_more_types_and_close_others(self):
        self.client.force_login(self.admin)
        res = self.client.post(reverse('apply_permission_save'), {'types': ['student', 'teacher', 'bogus']})
        self.assertRedirects(res, reverse('student_course_list'), fetch_redirect_response=False)
        self.assertEqual(CourseAccessSetting.allowed_types(), {'student', 'teacher'})
        self.assertTrue(self.apply(self.user('stu', 'student')))
        self.assertFalse(self.apply(self.user('mem', 'medulab_member')))   # 체크 해제한 유형은 신청할 수 없다
        self.client.force_login(User.objects.get(username='stu'))
        self.assertEqual(self.client.get(reverse('item_page', args=[self.item.id])).status_code, 200)
        self.client.force_login(User.objects.get(username='mem'))
        self.assertEqual(self.client.get(reverse('item_page', args=[self.item.id])).status_code, 302)

    def test_approval_is_still_required_for_member_types(self):
        CourseAccessSetting.objects.create(pk=1, apply_types=['medulab_member', 'student'])
        self.assertFalse(self.apply(self.user('pend', 'medulab_member', approved=False)))
        self.assertTrue(self.apply(self.user('stu', 'student', approved=False)))   # 가입 즉시 쓰는 유형

    def test_only_staff_can_change_it(self):
        url = reverse('apply_permission_save')
        self.assertEqual(self.client.post(url, {'types': ['general']}).status_code, 302)
        self.client.force_login(self.user('mem', 'medulab_member'))
        self.client.post(url, {'types': ['general']})
        self.assertFalse(CourseAccessSetting.objects.exists())

    def test_admin_sees_button_and_everyone_else_does_not(self):
        url = reverse('student_course_list')
        self.assertNotContains(self.client.get(url), 'applyPermBtn')
        self.client.force_login(self.user('mem', 'medulab_member'))
        self.assertNotContains(self.client.get(url), 'applyPermBtn')
        self.client.force_login(self.admin)
        page = self.client.get(url)
        self.assertContains(page, 'applyPermBtn')
        self.assertContains(page, 'name="types" value="teacher" checked')
        self.assertNotContains(page, 'name="types" value="student" checked')

    def test_denied_message_names_allowed_types(self):
        CourseAccessSetting.objects.create(pk=1, apply_types=['student'])
        self.client.force_login(self.user('gen', 'general'))
        res = self.client.post(reverse('student_course_apply', args=[self.program.id]), follow=True)
        self.assertContains(res, '학생회원')


class ProgramRuleTests(TestCase):
    """회원 유형별로 신청·학습할 수 있는 과정을 제한한다 (예: 강사회원은 Junior 과정만)"""

    def setUp(self):
        self.junior = LearningProgram.objects.create(name='AICE Junior 대비', is_active=True)
        self.other = LearningProgram.objects.create(name='다른 과정', is_active=True)
        self.items = {}
        for p in (self.junior, self.other):
            ch = Chapter.objects.create(program=p, number=1, title='단원')
            self.items[p.id] = Item.objects.create(chapter=ch, number=1, key='k', title='문항',
                                                   item_type='objective', answer_code='OK')
        self.admin = User.objects.create_user('adm', password='x', is_staff=True)
        self.teacher = User.objects.create_user('tch', password='x')
        self.teacher.profile.user_type, self.teacher.profile.is_approved = 'teacher', True
        self.teacher.profile.save()
        self.member = User.objects.create_user('mem', password='x')
        self.member.profile.user_type, self.member.profile.is_approved = 'medulab_member', True
        self.member.profile.save()

    def save_rule(self, **post):
        self.client.force_login(self.admin)
        data = {'types': ['teacher', 'medulab_member'], 'scope_teacher': 'some',
                'programs_teacher': [self.junior.id], 'scope_medulab_member': 'all'}
        data.update(post)
        return self.client.post(reverse('apply_permission_save'), data)

    def test_rule_is_saved_and_defaults_to_all_programs(self):
        self.assertIsNone(CourseAccessSetting.allowed_programs('teacher'))
        self.save_rule()
        self.assertEqual(CourseAccessSetting.allowed_programs('teacher'), {self.junior.id})
        self.assertIsNone(CourseAccessSetting.allowed_programs('medulab_member'))

    def test_empty_selection_is_rejected(self):
        self.save_rule(programs_teacher=[])
        self.assertFalse(CourseAccessSetting.objects.exists())

    def test_teacher_can_apply_and_learn_only_allowed_program(self):
        self.save_rule()
        self.client.force_login(self.teacher)
        self.client.post(reverse('student_course_apply', args=[self.junior.id]))
        self.client.post(reverse('student_course_apply', args=[self.other.id]))
        self.assertEqual(set(LearningEnrollment.objects.filter(user=self.teacher).values_list('program_id', flat=True)),
                         {self.junior.id})
        self.assertEqual(self.client.get(reverse('item_page', args=[self.items[self.junior.id].id])).status_code, 200)
        res = self.client.get(reverse('item_page', args=[self.items[self.other.id].id]), follow=True)
        self.assertRedirects(res, reverse('student_course_list'))
        self.assertContains(res, '이 과정을 신청할 수 없어요')
        self.assertContains(res, 'AICE Junior 대비')   # 가능한 과정 안내

    def test_grading_api_is_blocked_outside_allowed_programs(self):
        self.save_rule()
        self.client.force_login(self.teacher)
        ok = self.client.post(reverse('grade_code'), {'item_id': self.items[self.junior.id].id, 'selected_option': 'OK'})
        self.assertTrue(ok.json()['is_correct'])
        bad = self.client.post(reverse('grade_code'), {'item_id': self.items[self.other.id].id, 'selected_option': 'OK'})
        self.assertEqual(bad.status_code, 403)

    def test_unrestricted_type_and_staff_are_not_affected(self):
        self.save_rule()
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse('item_page', args=[self.items[self.other.id].id])).status_code, 200)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('item_page', args=[self.items[self.other.id].id])).status_code, 200)

    def test_list_shows_apply_button_only_for_allowed_programs(self):
        self.save_rule()
        self.client.force_login(self.teacher)
        page = self.client.get(reverse('student_course_list')).content.decode()
        self.assertIn(reverse('student_course_apply', args=[self.junior.id]), page)
        self.assertNotIn(reverse('student_course_apply', args=[self.other.id]), page)

    def test_modal_shows_scope_and_programs_for_admin(self):
        self.save_rule()
        self.client.force_login(self.admin)
        page = self.client.get(reverse('student_course_list')).content.decode()
        self.assertIn('name="scope_teacher" value="some" checked', page)
        self.assertIn('name="programs_teacher" value="%d" checked' % self.junior.id, page)
        self.assertNotIn('name="programs_teacher" value="%d" checked' % self.other.id, page)

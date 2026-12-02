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

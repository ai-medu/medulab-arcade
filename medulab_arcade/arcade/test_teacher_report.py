import datetime

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from courses.models import LearningProgram, LectureCode

from .models import Attendance, ClassEnrollment, SchoolClass, UserProfile


class TeacherReportTests(TestCase):
    def _user(self, username, user_type, real_name=''):
        user = User.objects.create_user(username, password='x')
        UserProfile.objects.update_or_create(
            user=user, defaults={'user_type': user_type, 'real_name': real_name, 'is_approved': True,
                                 'phone_number': '01012345678'})
        return user

    def _login(self, user):
        client = Client()
        client.force_login(user)
        return client

    def test_teacher_types_see_teacher_report_not_consult_landing(self):
        for user_type in ('teacher', 'medulab_teacher'):
            user = self._user(f't_{user_type}', user_type)
            res = self._login(user).get(reverse('my_report'))
            self.assertContains(res, '강사 리포트')
            self.assertNotContains(res, '상담 안내')
            self.assertNotContains(res, '상담안내')

    def test_other_site_members_still_get_consult_landing(self):
        res = self._login(self._user('g1', 'general')).get(reverse('my_report'))
        self.assertContains(res, '상담안내')

    def test_shows_only_own_classes_and_students_without_contact_info(self):
        teacher = self._user('teach1', 'teacher')
        other = self._user('teach2', 'medulab_teacher')
        student = self._user('s1', 'medulab_member', real_name='김하나')
        stranger = self._user('s2', 'medulab_member', real_name='타반학생')
        mine = SchoolClass.objects.create(name='내 반', teacher=teacher)
        theirs = SchoolClass.objects.create(name='남의 반', teacher=other)
        ClassEnrollment.objects.create(school_class=mine, student=student)
        ClassEnrollment.objects.create(school_class=theirs, student=stranger)
        Attendance.objects.create(user=student, date=timezone.localdate(), attendance_type=Attendance.TYPE_PRESENT)

        res = self._login(teacher).get(reverse('my_report'))
        self.assertContains(res, '내 반')
        self.assertContains(res, '김하나')
        self.assertContains(res, '출석')
        self.assertNotContains(res, '남의 반')
        self.assertNotContains(res, '타반학생')
        self.assertNotContains(res, '01012345678')
        self.assertNotContains(res, 's1')

    def test_empty_state_when_no_assigned_class(self):
        res = self._login(self._user('teach3', 'teacher')).get(reverse('my_report'))
        self.assertContains(res, '담당 반이나 특강 코드가 아직 없어요')

    def test_nav_label_for_teachers(self):
        res = self._login(self._user('teach4', 'teacher')).get(reverse('home'))
        self.assertContains(res, '강사 리포트')

    def test_staff_keeps_student_dashboard(self):
        staff = self._user('boss', 'teacher')
        staff.is_staff = True
        staff.save()
        res = self._login(staff).get(reverse('my_report'))
        self.assertNotContains(res, '담당 반이나 특강 코드가 아직 없어요')

    def test_shows_only_assigned_lecture_codes(self):
        teacher = self._user('teach5', 'teacher')
        other = self._user('teach6', 'medulab_teacher')
        program = LearningProgram.objects.create(name='AI 기초 과정')
        now = timezone.now()
        mine = LectureCode.objects.create(code='우리반특강', code_key='mine', program=program,
                                          start_at=now - datetime.timedelta(hours=1),
                                          end_at=now + datetime.timedelta(hours=1), max_guests=30)
        theirs = LectureCode.objects.create(code='남의특강', code_key='theirs', program=program,
                                            start_at=now, end_at=now + datetime.timedelta(hours=2), max_guests=30)
        mine.teachers.add(teacher)
        theirs.teachers.add(other)
        res = self._login(teacher).get(reverse('my_report'))
        self.assertContains(res, '우리반특강')
        self.assertContains(res, 'AI 기초 과정')
        self.assertContains(res, '입장 가능')
        self.assertNotContains(res, '남의특강')
        self.assertNotContains(res, '담당 반이나 특강 코드가 아직 없어요')
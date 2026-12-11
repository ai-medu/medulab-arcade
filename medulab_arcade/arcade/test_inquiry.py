import io
import json
import shutil
import tempfile

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .inquiry import QUESTION_CHECKS, RP_AI_FIELDS, RP_METHODS
from .models import InquiryCourse, InquiryExternalTeacher, InquiryImage, InquiryStudent

MEDIA = tempfile.mkdtemp(prefix='inquiry-test-')


def png(size=(2400, 1200)):
    out = io.BytesIO()
    Image.new('RGBA', size, (10, 120, 200, 128)).save(out, 'PNG')
    return SimpleUploadedFile('a.png', out.getvalue(), content_type='image/png')


@override_settings(INQUIRY_MEDIA_DIR=MEDIA)
class InquiryTest(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.course = InquiryCourse.objects.create(title='캠프', grade='중2', class_no=3)

    def enter(self, client=None, **over):
        client = client or Client()
        data = {'title': '캠프', 'grade': '중2', 'class_no': '3', 'number': '7', 'name': '김학생', 'pin': '1234'}
        data.update(over)
        return client, client.post(reverse('inquiry_enter'), data)

    def post_json(self, client, name, body):
        return client.post(reverse(name), json.dumps(body), content_type='application/json')

    def user(self, username, user_type=None, staff=False):
        user = User.objects.create_user(username, password='x', is_staff=staff)
        if user_type:
            user.profile.user_type, user.profile.is_approved = user_type, True
            user.profile.save()
        client = Client()
        client.force_login(user)
        return user, client

    def test_entry_pin_lock_and_reset(self):
        self.assertNotContains(Client().get(reverse('subject_inquiry')), 'name="code"')
        client, res = self.enter()
        self.assertRedirects(res, reverse('subject_inquiry'))
        self.assertContains(client.get(reverse('subject_inquiry')), '김학생')
        student = InquiryStudent.objects.get()
        self.assertNotIn('1234', student.pin_hash)

        self.assertContains(self.enter(name='다른이')[1], '처음 입장할 때와 달라요')
        for _ in range(4):
            self.enter(pin='0000')
        self.assertContains(self.enter()[1], '잠겼어요')

        _, teacher = self.user('boss', staff=True)
        teacher.post(reverse('inquiry_reset_pin', args=[student.pk]))
        self.assertEqual(self.enter(pin='9999')[1].status_code, 302)
        self.assertContains(self.enter(pin='1234')[1], '처음 입장할 때와 달라요')
        self.assertEqual(InquiryStudent.objects.count(), 1)

    def test_entry_without_pin(self):
        # 비밀번호를 비워도 들어오고, 정해 둔 적 없는 학생은 이름만 맞으면 다시 들어온다.
        client, res = self.enter(pin='')
        self.assertRedirects(res, reverse('subject_inquiry'))
        student = InquiryStudent.objects.get()
        self.assertEqual(student.pin_hash, '')
        self.assertEqual(self.enter(pin='')[1].status_code, 302)
        self.assertContains(self.enter(pin='', name='다른이')[1], '처음 입장할 때와 달라요')
        # 비밀번호를 적으면 그때부터 보호된다.
        self.assertEqual(self.enter(pin='4321')[1].status_code, 302)
        self.assertNotEqual(InquiryStudent.objects.get().pin_hash, '')
        self.assertContains(self.enter(pin='')[1], '처음 입장할 때와 달라요')
        self.assertContains(self.enter(pin='0000')[1], '처음 입장할 때와 달라요')
        self.assertEqual(self.enter(pin='4321')[1].status_code, 302)
        self.assertEqual(InquiryStudent.objects.count(), 1)
        self.assertNotContains(Client().get(reverse('subject_inquiry')), 'required autocomplete="new-password"')

    def test_assigned_instructor_sees_inquiry_course_in_report(self):
        teacher, client = self.user('coach', 'teacher')
        other, other_client = self.user('other', 'teacher')
        self.course.instructors.add(teacher)
        self.enter()
        html = client.get(reverse('my_report')).content.decode()
        self.assertIn('교과연계탐구 수업', html)
        self.assertIn(self.course.label, html)
        self.assertIn('1명', html)
        self.assertNotIn(self.course.label, other_client.get(reverse('my_report')).content.decode())

    def test_teacher_edits_and_deletes_student_row(self):
        self.enter()
        self.enter(number='8', name='이학생')
        first, second = InquiryStudent.objects.order_by('number')
        teacher, client = self.user('coach2', 'teacher')
        page = client.get(reverse('inquiry_course', args=[self.course.pk]))
        self.assertEqual(page.status_code, 302)   # 배치 전에는 열 수 없다
        self.course.instructors.add(teacher)
        self.assertContains(client.get(reverse('inquiry_course', args=[self.course.pk])), '관리')

        url = reverse('inquiry_student_update', args=[first.pk])
        self.assertEqual(client.post(url, {'number': '9', 'name': '  박  학생 '}).status_code, 200)
        first.refresh_from_db()
        self.assertEqual((first.number, first.name), (9, '박 학생'))
        self.assertEqual(client.post(url, {'number': '8', 'name': '박학생'}).status_code, 400)   # 번호 중복
        self.assertEqual(client.post(url, {'number': '0', 'name': '박학생'}).status_code, 400)
        self.assertEqual(client.post(url, {'number': '5', 'name': ''}).status_code, 400)

        # 배치되지 않은 강사·로그아웃 상태는 고치거나 지울 수 없다.
        _, stranger = self.user('stranger', 'teacher')
        self.assertEqual(stranger.post(url, {'number': '3', 'name': '해커'}).status_code, 403)
        self.assertEqual(stranger.post(reverse('inquiry_student_delete', args=[first.pk])).status_code, 403)
        self.assertEqual(Client().post(url, {'number': '3', 'name': '해커'}).status_code, 403)

        res = client.post(reverse('inquiry_student_delete', args=[first.pk]), HTTP_X_REQUESTED_WITH='fetch')
        self.assertEqual(res.json(), {'ok': True})
        self.assertEqual(InquiryStudent.objects.count(), 1)

    def test_bad_entry_and_closed_course(self):
        self.assertContains(self.enter(class_no='5')[1], '들어갈 수 없어요')
        self.assertContains(self.enter(grade='중1')[1], '들어갈 수 없어요')
        self.assertContains(self.enter(title='없는 학교')[1], '들어갈 수 없어요')
        self.assertContains(self.enter(title='')[1], '골라 주세요')
        self.assertContains(self.enter(class_no='99')[1], '다시 확인')
        self.assertContains(self.enter(pin='12ab')[1], '숫자 4자리')
        self.assertContains(self.enter(pin='123')[1], '숫자 4자리')
        self.course.is_open = False
        self.course.save()
        self.assertContains(self.enter()[1], '들어갈 수 없어요')
        self.assertEqual(InquiryStudent.objects.count(), 0)

    def test_course_name_decides_which_class(self):
        other = InquiryCourse.objects.create(title='다른 학교', grade='중2', class_no=3)
        InquiryCourse.objects.create(title='닫힌 학교', grade='중2', class_no=3, is_open=False)
        page = Client().get(reverse('subject_inquiry'))
        self.assertContains(page, '<option value="캠프">')
        self.assertContains(page, '<option value="다른 학교">')
        self.assertNotContains(page, '닫힌 학교')
        self.assertEqual(self.enter(title='다른 학교')[1].status_code, 302)
        self.assertEqual(InquiryStudent.objects.get().course, other)
        # 내 학교 입장이 꺼져 있으면 같은 학년·반의 다른 학교로 들어가지 않는다
        self.course.is_open = False
        self.course.save()
        self.assertContains(self.enter(number='8')[1], '들어갈 수 없어요')
        self.assertEqual(InquiryStudent.objects.count(), 1)

    def test_save_conflict_and_other_student(self):
        client, _ = self.enter()
        student = InquiryStudent.objects.get()
        data = {'step': 3, 'fields': {'tpReason': '좋아서', 'rpTopic': '주제', 'rpName': '김학생'}}
        body = {'student': student.pk, 'rev': 0, 'data': data}
        self.assertEqual(self.post_json(client, 'inquiry_save', body).json(), {'ok': True, 'rev': 1})
        self.assertEqual(self.post_json(client, 'inquiry_save', body).status_code, 409)
        student.refresh_from_db()
        self.assertEqual((student.step, student.sheet_filled, student.report_filled), (3, 1, 1))

        other, _ = self.enter(number='8', name='이학생')
        self.assertEqual(self.post_json(other, 'inquiry_save', {**body, 'rev': 1}).status_code, 401)
        self.assertEqual(self.post_json(Client(), 'inquiry_save', body).status_code, 401)
        big = {**body, 'data': {'fields': {'tpReason': 'a' * 400_000}}}
        self.assertEqual(self.post_json(client, 'inquiry_save', big).status_code, 413)

    def test_images_and_permissions(self):
        client, _ = self.enter()
        student = InquiryStudent.objects.get()
        url = reverse('inquiry_upload')
        form = {'student': student.pk, 'kind': 'slide', 'slot': 1}
        res = client.post(url, {**form, 'image': png()})
        self.assertEqual(res.status_code, 200, res.content)
        image = InquiryImage.objects.get()
        path = image.image.path
        with Image.open(path) as saved:
            self.assertEqual((saved.format, max(saved.size)), ('JPEG', 1600))
        # 같은 칸에 다시 올리면 바뀌고 늘지 않는다
        client.post(url, {**form, 'image': png((100, 100))})
        self.assertEqual(InquiryImage.objects.count(), 1)
        self.assertEqual(client.post(url, {**form, 'slot': 17, 'image': png()}).status_code, 400)
        fake = SimpleUploadedFile('a.png', b'<script>', content_type='image/png')
        self.assertEqual(client.post(url, {**form, 'image': fake}).status_code, 400)

        image_url = reverse('inquiry_image', args=[image.pk])
        res = client.get(image_url)
        self.assertEqual(res.status_code, 200)
        b''.join(res.streaming_content)
        res.close()
        self.assertEqual(Client().get(image_url).status_code, 403)
        other, _ = self.enter(number='8', name='이학생')
        self.assertEqual(other.get(image_url).status_code, 403)

        path = InquiryImage.objects.get().image.path
        client.post(reverse('inquiry_image_delete'), form)
        self.assertEqual(InquiryImage.objects.count(), 0)
        import os
        self.assertFalse(os.path.exists(path))

    def urls(self, student):
        return (reverse('inquiry_course_status', args=[self.course.pk]),
                reverse('inquiry_student_page', args=[student.pk]),
                reverse('inquiry_student_delete', args=[student.pk]))

    def test_assigned_instructor_sees_only_own_class(self):
        self.enter()
        status, detail, delete = self.urls(InquiryStudent.objects.get())
        other = InquiryCourse.objects.create(title='캠프', grade='중2', class_no=4)
        teacher, client = self.user('t1', 'teacher')
        _, boss = self.user('boss', staff=True)
        for visitor in (Client(), client):
            self.assertEqual(visitor.get(status).status_code, 403)
            self.assertEqual(visitor.get(detail).status_code, 302)
            self.assertEqual(visitor.post(delete).status_code, 403)

        assign = reverse('inquiry_courses_assign')
        self.assertEqual(client.post(assign, {'courses': [self.course.pk], 'instructors': [teacher.pk]}).status_code, 403)
        boss.post(assign, {'courses': [self.course.pk], 'instructors': [teacher.pk]})
        self.assertEqual(client.get(status).json()['students'][0]['name'], '김학생')
        self.assertContains(client.get(detail), '김학생')
        home = client.get(reverse('inquiry_teacher'))
        self.assertContains(home, '캠프 중2 3반')
        self.assertNotContains(home, '캠프 중2 4반')
        self.assertNotContains(home, '수업 만들기')
        self.assertEqual(client.get(reverse('inquiry_course_status', args=[other.pk])).status_code, 403)

        boss.post(reverse('inquiry_course_unassign', args=[self.course.pk]), {'account': teacher.pk})
        self.assertEqual(client.get(status).status_code, 403)

    def test_external_teacher_name_and_password(self):
        self.enter()
        status, detail, _ = self.urls(InquiryStudent.objects.get())
        second = InquiryCourse.objects.create(title='캠프', grade='중2', class_no=4)
        third = InquiryCourse.objects.create(title='캠프', grade='중2', class_no=5)
        _, boss = self.user('boss', staff=True)
        assign = reverse('inquiry_courses_assign')
        home = reverse('inquiry_teacher')
        both = [self.course.pk, second.pk]

        def post(**data):
            return boss.post(assign, data, follow=True)

        self.assertContains(post(courses=both, external_name='박강사'), '비밀번호도 정해')
        self.assertContains(post(courses=both, external_name='박강사', external_password='123'), '6자 이상')
        self.assertContains(post(courses=both), '강사를 골라')
        self.assertContains(post(external_name='박강사', external_password='teach-pass'), '반을 먼저')
        self.assertContains(post(courses=both, external_name='박강사', external_password='teach-pass'), '2개 반에')
        teacher = InquiryExternalTeacher.objects.get()
        self.assertEqual(set(teacher.courses.values_list('pk', flat=True)), set(both))
        self.assertContains(boss.get(home), '박강사 (외부)')

        guest = Client()
        login = reverse('inquiry_teacher_login')
        self.assertContains(guest.post(login, {'name': '박강사', 'password': 'nope'}), '맞지 않아요')
        self.assertRedirects(guest.post(login, {'name': '박강사', 'password': 'teach-pass'}), home)
        self.assertContains(guest.get(home), '캠프 중2 4반')
        self.assertNotContains(guest.get(home), '캠프 중2 5반')
        # 들어온 뒤에는 입력칸 대신 나가기가 보인다
        self.assertNotContains(guest.get(home), '외부 강사 들어가기')
        self.assertContains(guest.get(home), '박강사</b> 강사님으로')
        guest.post(reverse('inquiry_teacher_logout'))
        self.assertContains(guest.get(home), '외부 강사 들어가기')
        self.assertNotContains(guest.get(home), '캠프 중2 4반')
        self.assertEqual(guest.get(status).status_code, 403)
        guest.post(login, {'name': '박강사', 'password': 'teach-pass'})
        self.assertTrue(guest.get(status).json()['students'][0]['online'])
        self.assertContains(guest.get(detail), '김학생')
        self.assertEqual(guest.get(reverse('inquiry_course', args=[third.pk])).status_code, 302)

        # 비밀번호를 비우고 반을 더하면 그대로, 새로 적으면 바뀌고 다시 들어와야 한다
        post(courses=[third.pk], external_name='박강사')
        self.assertEqual(guest.get(reverse('inquiry_course', args=[third.pk])).status_code, 200)
        self.assertContains(post(courses=[third.pk], external_name='박강사', external_password='changed-pass'),
                            '새 것으로 바뀌었어요')
        self.assertEqual(guest.get(status).status_code, 403)

        boss.post(reverse('inquiry_courses_delete'), {'courses': [self.course.pk, second.pk, third.pk]})
        self.assertEqual((InquiryCourse.objects.count(), InquiryStudent.objects.count(),
                          InquiryExternalTeacher.objects.count()), (0, 0, 0))

    def test_staff_creates_edits_deletes_classes(self):
        _, boss = self.user('boss', staff=True)
        home = reverse('inquiry_teacher')
        self.assertContains(boss.get(home), '수업 만들기')
        self.assertNotContains(boss.get(home), '외부 강사 비밀번호 (계정 없는 강사용')
        create = reverse('inquiry_course_create')

        def post(url, **data):
            return boss.post(url, data, follow=True)

        self.assertContains(post(create, title='금호중앙중', grade='중1', count='0'), '확인해 주세요')
        self.assertContains(post(create, title='금호중앙중', grade='초1', count='3'), '확인해 주세요')
        self.assertContains(post(create, title='금호중앙중', grade='중1', count='9'), '반 9개를 만들었어요')
        made = InquiryCourse.objects.filter(title='금호중앙중', grade='중1')
        self.assertEqual(list(made.values_list('class_no', flat=True)), list(range(1, 10)))
        self.assertContains(post(create, title='금호중앙중', grade='중1', count='10'), '반 1개를 만들었어요')
        self.assertContains(post(create, title='금호중앙중', grade='중1', count='2'), '이미 모두 있어요')

        self.enter()
        student = InquiryStudent.objects.get()
        update = reverse('inquiry_course_update', args=[self.course.pk])
        self.assertContains(post(update, title='금호중앙중', grade='중1', class_no='2', is_open='1'), '이미 있어요')
        post(update, title='새 이름', grade='중3', class_no='8', is_open='1')
        self.course.refresh_from_db()
        student.refresh_from_db()
        self.assertEqual((self.course.label, student.grade, student.class_no), ('새 이름 중3 8반', '중3', 8))
        # 반을 고친 뒤에도 같은 비밀번호로 들어온다
        self.assertEqual(self.enter(title='새 이름', grade='중3', class_no='8')[1].status_code, 302)
        self.assertEqual(InquiryStudent.objects.count(), 1)

        boss.post(reverse('inquiry_students_clear', args=[self.course.pk]))
        self.assertEqual(InquiryStudent.objects.count(), 0)
        post(reverse('inquiry_courses_delete'), courses=[self.course.pk])
        self.assertFalse(InquiryCourse.objects.filter(pk=self.course.pk).exists())

    def test_staff_turns_entry_off_and_on(self):
        second = InquiryCourse.objects.create(title='캠프', grade='중2', class_no=4)
        teacher, other_client = self.user('t1', 'teacher')
        self.course.instructors.add(teacher)
        _, boss = self.user('boss', staff=True)
        url = reverse('inquiry_courses_open')
        both = [self.course.pk, second.pk]
        self.assertEqual(other_client.post(url, {'courses': both, 'is_open': '0'}).status_code, 403)
        self.assertContains(boss.post(url, {'is_open': '0'}, follow=True), '먼저 골라')
        self.assertContains(boss.post(url, {'courses': both, 'is_open': '0'}, follow=True), '2개 반의 학생 입장을 껐어요')
        self.assertContains(self.enter()[1], '들어갈 수 없어요')
        res = boss.post(url, {'courses': [self.course.pk], 'is_open': '1'}, follow=True)
        self.assertContains(res, 'aria-checked="true"')
        self.assertContains(res, 'aria-checked="false"')
        self.assertEqual(self.enter()[1].status_code, 302)

    def test_teachers_browse_tool_with_example_button(self):
        solo = reverse('subject_inquiry') + '?solo=1'
        home = reverse('inquiry_teacher')
        teacher_home = f'href="{home}">← 선생님 화면'

        def check(client, is_teacher):
            res = client.get(solo)
            for needle in (teacher_home, 'tpExampleBtn', 'tpPresentBtn', 'const TP_EXAMPLE', 'id="slGallery"'):
                (self.assertContains if is_teacher else self.assertNotContains)(res, needle)
            (self.assertContains if is_teacher else self.assertNotContains)(client.get(home), '발표자료 보기')

        check(Client(), False)
        check(self.user('kid', 'student')[1], False)
        check(self.user('boss', staff=True)[1], True)
        check(self.user('t1', 'teacher')[1], True)

        outside = InquiryExternalTeacher.objects.create(name='박강사', password=make_password('teach-pass'))
        outside.courses.add(self.course)
        guest = Client()
        guest.post(reverse('inquiry_teacher_login'), {'name': '박강사', 'password': 'teach-pass'})
        check(guest, True)
        # 같은 컴퓨터에 학생이 들어와 있어도 선생님은 연습 화면을 보고, 학생에게는 예시 입력이 없다
        self.enter(client=guest)
        check(guest, True)
        self.assertNotContains(guest.get(reverse('subject_inquiry')), 'tpExampleBtn')
        student, _ = self.enter(number='8', name='이학생')
        self.assertContains(student.get(solo), '이학생')
        self.assertNotContains(student.get(solo), 'tpExampleBtn')

    def test_teacher_view_escapes_and_labels(self):
        client, _ = self.enter(name='<b>x</b>')
        student = InquiryStudent.objects.get()
        data = {'fields': {'tpReason': '<script>alert(1)</script>', 'rpTopic': '<i>빛과 식물</i>',
                           'rpAiCompare': '표로 정리돼서 비교하기 쉬웠다'},
                'checks': ['rpMethods|인터넷 자료 조사', f'tpQCheck|{QUESTION_CHECKS[0]}'],
                'summary': {'subject': '과학', 'unit': '빛'}}
        self.post_json(client, 'inquiry_save', {'student': student.pk, 'rev': 0, 'data': data})
        _, boss = self.user('boss', staff=True)
        res = boss.get(reverse('inquiry_student_page', args=[student.pk]))
        self.assertNotContains(res, '<script>alert(1)')
        self.assertNotContains(res, '<b>x</b>')
        self.assertContains(res, '과학 · 빛')
        # 보고서는 학생이 인쇄하는 양식 그대로 보인다
        self.assertContains(res, '교과연계 탐구보고서')
        self.assertContains(res, '&lt;i&gt;빛과 식물&lt;/i&gt;')
        self.assertContains(res, '생성형 AI')
        self.assertContains(res, '두 질문의 답변은 어떻게 달랐나요?')
        self.assertContains(res, '표로 정리돼서 비교하기 쉬웠다')
        self.assertContains(res, '☑ 인터넷 자료 조사')
        self.assertContains(res, '☐ 관찰')
        # 서버의 선택 항목이 학생 화면의 목록과 같은지
        page = client.get(reverse('subject_inquiry'))
        self.assertContains(res, f'☑ {QUESTION_CHECKS[0]}')
        self.assertContains(res, f'☐ {QUESTION_CHECKS[1]}')
        for label in RP_METHODS + QUESTION_CHECKS + [label for _, label in RP_AI_FIELDS]:
            self.assertContains(page, f"'{label}'")


class LessonShortcutTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.boss = Client()
        self.boss.force_login(User.objects.create_user('boss', password='x', is_staff=True))

    def save(self, **extra):
        from django.utils import timezone
        data = {'title': 'AI활용 교과연계탐구', 'note': '금호중앙중 1학년', 'page': reverse('subject_inquiry'),
                'start_date': str(timezone.localdate()), 'end_date': '', 'is_active': '1'}
        data.update(extra)
        return self.boss.post(reverse('lesson_shortcut_save'), data)

    def test_shows_on_home_to_everyone_only_on_set_dates(self):
        from datetime import timedelta

        from django.utils import timezone
        today = timezone.localdate()
        self.assertNotContains(Client().get(reverse('home')), '오늘 수업 바로가기')
        self.assertEqual(self.save().status_code, 302)
        page = Client().get(reverse('home'))                       # 로그인하지 않은 학생도 본다
        self.assertContains(page, '오늘 수업 바로가기')
        self.assertContains(page, 'href="%s"' % reverse('subject_inquiry'))
        self.assertContains(page, '금호중앙중 1학년')
        self.save(title='내일 것', start_date=str(today + timedelta(days=1)))
        self.save(title='어제 것', start_date=str(today - timedelta(days=1)))
        self.save(title='기간 중', start_date=str(today - timedelta(days=2)), end_date=str(today + timedelta(days=1)))
        self.save(title='꺼 둔 것', is_active='')
        html = Client().get(reverse('home')).content.decode()
        self.assertIn('기간 중', html)
        for hidden in ('내일 것', '어제 것', '꺼 둔 것'):
            self.assertNotIn(hidden, html)

    def test_old_today_lessons_panel_gone(self):
        self.assertNotContains(self.boss.get(reverse('home')), '오늘의 수업')

    def test_only_staff_manage_and_validation(self):
        self.assertEqual(Client().post(reverse('lesson_shortcut_save'), {}).status_code, 302)
        self.assertEqual(Client().get(reverse('lesson_shortcut_admin')).status_code, 302)
        self.save(title='', page='custom', custom_url='javascript:alert(1)')
        from .models import LessonShortcut
        self.assertFalse(LessonShortcut.objects.exists())
        self.save(page='custom', custom_url='javascript:alert(1)')
        self.assertFalse(LessonShortcut.objects.exists())            # 위험한 주소는 거부
        self.save(page='custom', custom_url='/special/')
        item = LessonShortcut.objects.get()
        self.assertEqual(item.url, '/special/')
        page = self.boss.get(reverse('lesson_shortcut_admin'))
        self.assertContains(page, 'data-url="/special/"')                 # 목록에 보이고 수정 모달로 불러온다
        self.assertContains(page, 'id="lsNewBtn"')
        self.boss.post(reverse('lesson_shortcut_delete', args=[item.pk]))
        self.assertFalse(LessonShortcut.objects.exists())

    def test_toggle_active(self):
        from .models import LessonShortcut
        self.save()
        item = LessonShortcut.objects.get()
        url = reverse('lesson_shortcut_toggle', args=[item.pk])
        self.assertEqual(Client().post(url).status_code, 302)               # 로그인 필요
        self.assertEqual(self.boss.get(url).status_code, 405)               # POST 만
        self.assertEqual(self.boss.post(url).json(), {'ok': True, 'active': False})
        self.assertNotContains(Client().get(reverse('home')), '금호중앙중')
        self.assertEqual(self.boss.post(url).json(), {'ok': True, 'active': True})
        self.assertContains(Client().get(reverse('home')), '금호중앙중')

    def test_pick_specific_dates(self):
        from datetime import timedelta

        from django.utils import timezone

        from .models import LessonShortcut
        today = timezone.localdate()
        d = lambda n: (today + timedelta(days=n)).isoformat()
        res = self.boss.post(reverse('lesson_shortcut_save'), {
            'title': '골라서', 'note': '금호중앙중', 'page': reverse('subject_inquiry'), 'mode': 'dates',
            'dates': f'{d(3)},{d(0)},{d(0)},{d(9)},엉터리', 'is_active': '1'})
        self.assertEqual(res.status_code, 302)
        item = LessonShortcut.objects.get()
        self.assertEqual(item.date_list, sorted({d(0), d(3), d(9)}))
        self.assertEqual((item.start_date, item.end_date), (today, today + timedelta(days=9)))
        self.assertContains(Client().get(reverse('home')), '골라서')             # 오늘이 선택된 날짜에 있어서 보인다
        item.dates = f',{d(3)},{d(9)},'                                         # 오늘이 빠지면 사이 날짜라도 안 보인다
        item.save()
        self.assertNotContains(Client().get(reverse('home')), '골라서')
        self.assertContains(self.boss.get(reverse('lesson_shortcut_admin')), 'data-dates=",%s,%s,"' % (d(3), d(9)))
        empty = self.boss.post(reverse('lesson_shortcut_save'), {
            'title': 'x', 'page': reverse('subject_inquiry'), 'mode': 'dates', 'dates': ''})
        self.assertEqual(LessonShortcut.objects.count(), 1)                     # 날짜를 하나도 안 골랐으면 저장 안 함


class NotificationAllPageTests(TestCase):
    def test_staff_sees_all_notifications_page_and_link_in_bell(self):
        from django.contrib.auth.models import User

        from .models import AdminNotification
        AdminNotification.objects.create(kind='x', title='새 회원가입 — 홍길동', body='학생회원')
        boss = Client()
        boss.force_login(User.objects.create_user('b', password='x', is_staff=True))
        page = boss.get(reverse('admin_notification_all'))
        self.assertContains(page, '새 회원가입 — 홍길동')
        self.assertContains(boss.get(reverse('home')), reverse('admin_notification_all'))
        self.assertEqual(Client().get(reverse('admin_notification_all')).status_code, 302)
        stranger = Client()
        stranger.force_login(User.objects.create_user('s', password='x'))
        self.assertEqual(stranger.get(reverse('admin_notification_all')).status_code, 302)

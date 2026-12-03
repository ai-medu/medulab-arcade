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

from .models import InquiryCourse, InquiryImage, InquiryStudent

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
        self.course = InquiryCourse.objects.create(
            title='캠프', code='ABC234', classes={'중2': [3, 4]}, teacher_password=make_password('teach-pass'))

    def enter(self, client=None, **over):
        client = client or Client()
        data = {'grade': '중2', 'class_no': '3', 'number': '7', 'name': '김학생', 'pin': '1234'}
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

    def test_bad_entry_and_closed_course(self):
        self.assertContains(self.enter(class_no='5')[1], '들어갈 수 있는 수업이 없어요')
        self.assertContains(self.enter(grade='중1')[1], '들어갈 수 있는 수업이 없어요')
        self.assertContains(self.enter(class_no='99')[1], '다시 확인')
        self.assertContains(self.enter(pin='12ab')[1], '숫자 4자리')
        self.course.is_open = False
        self.course.save()
        self.assertContains(self.enter()[1], '들어갈 수 있는 수업이 없어요')
        self.assertEqual(InquiryStudent.objects.count(), 0)

    def test_same_class_in_two_open_courses_asks_which(self):
        other = InquiryCourse.objects.create(title='다른 학교', code='XYZ789', classes={'중2': [3]})
        res = self.enter()[1]
        self.assertContains(res, '수업을 골라 주세요')
        self.assertContains(res, '다른 학교')
        self.assertEqual(InquiryStudent.objects.count(), 0)
        self.assertEqual(self.enter(course=str(other.pk))[1].status_code, 302)
        self.assertEqual(InquiryStudent.objects.get().course, other)
        self.assertEqual(self.enter(class_no='4')[1].status_code, 302)   # 겹치지 않는 반은 바로 입장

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
        self.assertEqual(client.post(url, {**form, 'slot': 8, 'image': png()}).status_code, 400)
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

    def test_teacher_access(self):
        self.enter()
        student = InquiryStudent.objects.get()
        status = reverse('inquiry_course_status', args=[self.course.pk])
        detail = reverse('inquiry_student_page', args=[student.pk])
        delete = reverse('inquiry_student_delete', args=[student.pk])

        teacher, teacher_client = self.user('t1', 'teacher')
        for client in (Client(), teacher_client):
            self.assertEqual(client.get(status).status_code, 403)
            self.assertEqual(client.get(detail).status_code, 302)
            self.assertEqual(client.post(delete).status_code, 403)

        self.course.instructors.add(teacher)
        self.assertEqual(teacher_client.get(status).json()['students'][0]['name'], '김학생')
        self.assertContains(teacher_client.get(detail), '김학생')
        self.assertContains(teacher_client.get(reverse('inquiry_teacher')), '캠프')
        self.assertEqual(teacher_client.post(reverse('inquiry_course_delete', args=[self.course.pk])).status_code, 403)

        guest = Client()
        login = reverse('inquiry_teacher_login')
        self.assertContains(guest.post(login, {'code': 'ABC234', 'password': 'nope'}), '맞지 않아요')
        self.assertRedirects(guest.post(login, {'code': 'abc234', 'password': 'teach-pass'}),
                             reverse('inquiry_course', args=[self.course.pk]))
        self.assertTrue(guest.get(status).json()['students'][0]['online'])
        self.assertContains(guest.get(reverse('inquiry_course', args=[self.course.pk])), 'ABC234')
        self.course.teacher_password = make_password('changed-pass')
        self.course.save()
        self.assertEqual(guest.get(status).status_code, 403)

    def test_staff_manages_course(self):
        teacher, _ = self.user('t1', 'teacher')
        _, boss = self.user('boss', staff=True)
        self.assertContains(boss.get(reverse('inquiry_teacher')), '새 수업 만들기')
        create = reverse('inquiry_course_create')
        form = {'title': '새 수업', 'password': 'abcdef', 'instructors': [teacher.pk]}
        self.assertContains(boss.post(create, form), '한 개 이상')
        self.assertContains(boss.post(create, {**form, 'classes_0': '1,abc'}), '숫자로 적어')
        self.assertContains(boss.post(create, {**form, 'classes_0': '31'}), '숫자로 적어')
        res = boss.post(create, {**form, 'classes_0': '1-3, 5', 'classes_3': '2'})
        course = InquiryCourse.objects.get(title='새 수업')
        self.assertRedirects(res, reverse('inquiry_course', args=[course.pk]))
        self.assertEqual(list(course.instructors.all()), [teacher])
        self.assertEqual(course.classes, {'중1': [1, 2, 3, 5], '고1': [2]})
        page = boss.get(reverse('inquiry_course', args=[course.pk]))
        self.assertContains(page, '중1 1-3,5반 · 고1 2반')
        self.assertContains(page, 'value="1-3,5"')
        status = boss.get(reverse('inquiry_course_status', args=[course.pk])).json()
        self.assertEqual(status['classes'][-1], ['고1', 2])
        self.assertContains(boss.get(reverse('inquiry_course', args=[course.pk])), '수업 설정')
        boss.post(reverse('inquiry_course_update', args=[course.pk]), {'title': '바꾼 이름', 'classes_1': '7'})
        course.refresh_from_db()
        self.assertEqual((course.title, course.is_open, course.instructors.count()), ('바꾼 이름', False, 0))
        self.assertEqual(course.classes, {'중2': [7]})

        self.enter()
        self.enter(class_no='4')
        boss.post(reverse('inquiry_class_delete', args=[self.course.pk]), {'grade': '중2', 'class_no': '3'})
        self.assertEqual(list(InquiryStudent.objects.values_list('class_no', flat=True)), [4])
        boss.post(reverse('inquiry_course_delete', args=[self.course.pk]))
        self.assertEqual(InquiryStudent.objects.count(), 0)

    def test_teacher_view_escapes_and_labels(self):
        client, _ = self.enter(name='<b>x</b>')
        student = InquiryStudent.objects.get()
        data = {'fields': {'tpReason': '<script>alert(1)</script>'}, 'checks': ['rpMethods|인터넷 조사'],
                'summary': {'subject': '과학', 'unit': '빛'}}
        self.post_json(client, 'inquiry_save', {'student': student.pk, 'rev': 0, 'data': data})
        _, boss = self.user('boss', staff=True)
        res = boss.get(reverse('inquiry_student_page', args=[student.pk]))
        self.assertNotContains(res, '<script>alert(1)')
        self.assertNotContains(res, '<b>x</b>')
        self.assertContains(res, '과학 · 빛')
        self.assertContains(res, '인터넷 조사')

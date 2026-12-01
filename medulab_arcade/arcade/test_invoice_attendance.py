import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Attendance, ClassAttendance, ClassDiscountType, ClassEnrollment, ScheduleEvent, SchoolClass, TuitionInvoice
from .views import compute_invoice_amounts, _presence_for_dates


class _KwonwooOctober:
    """김권우의 10월: 토요일 수업, 10/3 개천절, 10/10 결석(기록 없음), 10/17 보강, 10/24·10/31 출석"""

    def setUp(self):
        self.kid = User.objects.create_user('kid', password='x')
        self.klass = SchoolClass.objects.create(name='집중성장 토-오후반', tuition_fee=200000, monthly_sessions=4, days_of_week='6')
        self.enrollment = ClassEnrollment.objects.create(school_class=self.klass, student=self.kid)
        tz = timezone.get_current_timezone()
        ScheduleEvent.objects.create(title='개천절', event_type=ScheduleEvent.EVENT_TYPE_HOLIDAY, is_active=True,
                                     start_date=datetime.datetime(2026, 10, 3, tzinfo=tz),
                                     end_date=datetime.datetime(2026, 10, 3, tzinfo=tz))
        for day, kind in ((17, Attendance.TYPE_MAKEUP), (24, Attendance.TYPE_PRESENT), (31, Attendance.TYPE_PRESENT)):
            Attendance.objects.create(user=self.kid, date=datetime.date(2026, 10, day), attendance_type=kind)

    def _calc(self):
        return compute_invoice_amounts(self.klass, self.enrollment, datetime.date(2026, 11, 30))


class InvoiceAttendanceTests(_KwonwooOctober, TestCase):

    def test_no_record_falls_back_to_real_checkins(self):
        calc = self._calc()
        # 수업일 10/10, 17, 24, 31 중 10/10 한 번만 결석 (개천절 10/3 은 수업이 없으니 제외)
        self.assertEqual(calc['absence_count'], 1)
        self.assertEqual(calc['absence_deduction'], 50000)
        self.assertEqual(calc['amount'], 150000)

    def test_saved_attendance_sheet_wins_over_checkins(self):
        ClassAttendance.objects.create(enrollment=self.enrollment, date=datetime.date(2026, 10, 10), is_present=True)
        ClassAttendance.objects.create(enrollment=self.enrollment, date=datetime.date(2026, 10, 17), is_present=False)
        calc = self._calc()
        self.assertEqual(calc['absence_count'], 1)  # 10/10 은 출석부에서 출석으로 고쳐졌고, 10/17 이 결석으로 바뀜
        dates = [datetime.date(2026, 10, 10), datetime.date(2026, 10, 17)]
        self.assertEqual(_presence_for_dates(self.enrollment, dates),
                         {datetime.date(2026, 10, 10): True, datetime.date(2026, 10, 17): False})

    def test_attended_makeup_is_not_deducted(self):
        absent, makeup = datetime.date(2026, 10, 10), datetime.date(2026, 11, 3)
        ClassAttendance.objects.create(enrollment=self.enrollment, date=absent, is_present=False)
        record = Attendance.objects.create(user=self.kid, date=makeup, attendance_type=Attendance.TYPE_PLANNED,
                                           makeup_for=absent)
        self.assertEqual(self._calc()['absence_count'], 1)   # 예정만으로는 차감
        record.attendance_type = Attendance.TYPE_MAKEUP
        record.save()
        calc = self._calc()
        self.assertEqual((calc['absence_count'], calc['amount']), (0, 200000))
        self.client.force_login(User.objects.create_user('boss', password='x', is_staff=True))
        inv = TuitionInvoice.objects.create(student=self.kid, school_class=self.klass, amount=200000,
                                            base_amount=200000, due_date=datetime.date(2026, 11, 30))
        page = self.client.get(reverse('tuition_invoice_attendance_detail', args=[inv.id]))
        self.assertContains(page, '11/3 보강 (차감 안 함)')

    def test_home_access_is_not_attendance(self):
        Attendance.objects.filter(date=datetime.date(2026, 10, 24)).update(attendance_type=Attendance.TYPE_ACCESS)
        self.assertEqual(self._calc()['absence_count'], 2)

    def test_holiday_is_not_counted_as_absence(self):
        Attendance.objects.create(user=self.kid, date=datetime.date(2026, 10, 10), attendance_type=Attendance.TYPE_PRESENT)
        self.assertEqual(self._calc()['absence_count'], 0)

    def test_attendance_modal_shows_absence(self):
        staff = User.objects.create_user('boss', password='x', is_staff=True)
        self.client.force_login(staff)
        inv = TuitionInvoice.objects.create(student=self.kid, school_class=self.klass, amount=150000, base_amount=200000,
                                            due_date=datetime.date(2026, 11, 30), absence_count=1, absence_deduction=50000)
        res = self.client.get(reverse('tuition_invoice_attendance_detail', args=[inv.id]))
        cells = {c['date']: c['is_present'] for c in res.context['cells']}
        self.assertEqual(cells, {datetime.date(2026, 10, 10): False, datetime.date(2026, 10, 17): True,
                                 datetime.date(2026, 10, 24): True, datetime.date(2026, 10, 31): True})


class RecalcInvoiceTests(_KwonwooOctober, TestCase):
    def setUp(self):
        super().setUp()
        self.staff = User.objects.create_user('boss', password='x', is_staff=True)
        self.client.force_login(self.staff)

    def _invoice(self, **kw):
        defaults = dict(student=self.kid, school_class=self.klass, amount=195000, base_amount=200000,
                        discount_reason='친구소개', discount_amount=5000, due_date=datetime.date(2026, 11, 30))
        defaults.update(kw)
        return TuitionInvoice.objects.create(**defaults)

    def _recalc(self, *invoices):
        return self.client.post(reverse('tuition_invoice_bulk_action'),
                                {'bulk_action': 'recalc', 'invoice_ids': [i.id for i in invoices]}, follow=True)

    def test_recalc_updates_absence_and_keeps_discount(self):
        inv = self._invoice()
        res = self._recalc(inv)
        inv.refresh_from_db()
        # 결석 1회 차감 = (수업비 200,000 - 기본할인 5,000) ÷ 4회 = 48,750원
        self.assertEqual((inv.absence_count, inv.absence_deduction, inv.amount), (1, 48750, 146250))
        self.assertEqual((inv.discount_reason, inv.discount_amount), ('친구소개', 5000))
        self.assertEqual(inv.attended_count, 3)  # 전월 출석 3/4
        self.assertIn('금액 변경 1건', ' '.join(str(m) for m in res.context['messages']))
        self._recalc(inv)  # 한 번 더 해도 그대로
        inv.refresh_from_db()
        self.assertEqual(inv.amount, 146250)

    def test_recalc_skips_manual_paid_and_canceled(self):
        manual = self._invoice(amount=1000)
        paid = self._invoice(status=TuitionInvoice.STATUS_PAID, due_date=datetime.date(2026, 11, 29))
        canceled = self._invoice(status=TuitionInvoice.STATUS_CANCELED, due_date=datetime.date(2026, 11, 28))
        res = self._recalc(manual, paid, canceled)
        for inv, amount in ((manual, 1000), (paid, 195000), (canceled, 195000)):
            inv.refresh_from_db()
            self.assertEqual((inv.amount, inv.absence_count), (amount, 0))
        text = ' '.join(str(m) for m in res.context['messages'])
        self.assertIn('금액 변경 0건', text)
        self.assertIn('직접 수정', text)

    def test_recalc_keeps_extra_discount(self):
        inv = self._invoice(amount=185000, extra_discount_reason='직접입력', extra_discount_amount=10000)
        self._recalc(inv)
        inv.refresh_from_db()
        self.assertEqual((inv.absence_deduction, inv.extra_discount_amount, inv.amount), (48750, 10000, 136250))

    def test_non_staff_cannot_recalc(self):
        inv = self._invoice()
        self.client.force_login(self.kid)
        self.client.post(reverse('tuition_invoice_bulk_action'), {'bulk_action': 'recalc', 'invoice_ids': [inv.id]})
        inv.refresh_from_db()
        self.assertEqual(inv.amount, 195000)


class DiscountedSessionFeeTests(TestCase):
    """결석 1회 차감 = (수업비 - 기본할인) ÷ 월 출석 횟수. 수업비 140,000원, 기본할인 5,000원이면 33,750원"""

    def setUp(self):
        self.kid = User.objects.create_user('kid', password='x')
        self.klass = SchoolClass.objects.create(name='맞춤성장 토요반', tuition_fee=140000, monthly_sessions=4, days_of_week='6')
        self.enrollment = ClassEnrollment.objects.create(school_class=self.klass, student=self.kid,
                                                         discount_reason='친구소개', discount_amount=5000)
        # 2026년 10월 토요일: 3(개천절 제외) 10 17 24 31 중 10/10 한 번만 결석
        tz = timezone.get_current_timezone()
        ScheduleEvent.objects.create(title='개천절', event_type=ScheduleEvent.EVENT_TYPE_HOLIDAY, is_active=True,
                                     start_date=datetime.datetime(2026, 10, 3, tzinfo=tz),
                                     end_date=datetime.datetime(2026, 10, 3, tzinfo=tz))
        for day in (17, 24, 31):
            Attendance.objects.create(user=self.kid, date=datetime.date(2026, 10, day), attendance_type=Attendance.TYPE_PRESENT)

    def test_one_absence_deducts_discounted_fee_quarter(self):
        calc = compute_invoice_amounts(self.klass, self.enrollment, datetime.date(2026, 11, 30))
        self.assertEqual(self.klass.per_session_fee_after(5000), 33750)
        self.assertEqual((calc['absence_count'], calc['absence_deduction'], calc['discount_amount']), (1, 33750, 5000))
        self.assertEqual(calc['amount'], 140000 - 5000 - 33750)  # 101,250원

    def test_no_discount_uses_full_fee(self):
        self.enrollment.discount_amount = 0
        self.enrollment.save()
        calc = compute_invoice_amounts(self.klass, self.enrollment, datetime.date(2026, 11, 30))
        self.assertEqual((calc['absence_deduction'], calc['amount']), (35000, 105000))

    def test_discount_override_changes_per_session_fee(self):
        calc = compute_invoice_amounts(self.klass, self.enrollment, datetime.date(2026, 11, 30),
                                       discount_override=('직접입력', 20000))
        self.assertEqual(calc['absence_deduction'], 30000)  # (140,000 - 20,000) ÷ 4
        self.assertEqual(calc['amount'], 140000 - 20000 - 30000)

    def test_deduction_never_exceeds_discounted_fee(self):
        Attendance.objects.filter(user=self.kid).delete()  # 4회 모두 결석
        calc = compute_invoice_amounts(self.klass, self.enrollment, datetime.date(2026, 11, 30))
        # 4회 결석이어도 맞춤성장반은 2026년 청구서에서 2회까지만 차감
        self.assertEqual((calc['absence_count'], calc['absence_deduction'], calc['amount']), (4, 67500, 67500))
        self.klass.name = '상한 없는 반'
        calc = compute_invoice_amounts(self.klass, self.enrollment, datetime.date(2026, 11, 30))
        self.assertEqual((calc['absence_count'], calc['absence_deduction'], calc['amount']), (4, 135000, 0))


class AbsenceLimitTests(TestCase):
    """결석 차감 상한: 2027년 1월 청구서부터 맞춤성장 1회·집중성장 0회 (그 전에는 2회·1회)"""

    def setUp(self):
        self.staff = User.objects.create_user('boss', password='x', is_staff=True)
        self.client.force_login(self.staff)
        ClassDiscountType.objects.update_or_create(name='결석차감', defaults={'is_absence': True})
        self.due = datetime.date(2026, 11, 30)   # 10월 토요일 3·10·17·24·31, 출석 기록이 없으면 모두 결석

    def _enroll(self, name, fee=200000):
        klass = SchoolClass.objects.create(name=name, tuition_fee=fee, monthly_sessions=4, days_of_week='6')
        kid = User.objects.create_user(f'kid{klass.pk}', password='x')
        return klass, ClassEnrollment.objects.create(school_class=klass, student=kid)

    def test_limit_depends_on_class_type(self):
        for name, limit, deducted in (('AI로봇코딩 맞춤성장 토요반A', 2, 100000), ('AI로봇코딩 집중성장 토-오후반', 1, 50000),
                                      ('AI로봇코딩 융합성장 월수반', None, 200000)):
            klass, enrollment = self._enroll(name)
            calc = compute_invoice_amounts(klass, enrollment, self.due)
            self.assertEqual(klass.absence_limit, limit, name)
            self.assertGreater(calc['absence_count'], 2, name)   # 결석 횟수는 실제대로 기록
            self.assertEqual(calc['absence_deduction'], deducted, name)

    def test_fewer_absences_than_limit_are_all_deducted(self):
        klass, enrollment = self._enroll('맞춤성장 토요반', 140000)
        for day in (3, 10, 17, 24):
            ClassAttendance.objects.create(enrollment=enrollment, date=datetime.date(2026, 10, day), is_present=True)
        ClassAttendance.objects.create(enrollment=enrollment, date=datetime.date(2026, 10, 31), is_present=False)
        calc = compute_invoice_amounts(klass, enrollment, self.due)
        self.assertEqual((calc['absence_count'], calc['absence_deduction']), (1, 35000))

    def test_extra_absence_discount_is_capped_too(self):
        klass, enrollment = self._enroll('집중성장 토-오후반')
        calc = compute_invoice_amounts(klass, enrollment, self.due, extra=('결석차감', 0, 3))
        self.assertEqual((calc['extra_absence_count'], calc['extra_discount_amount'], calc['amount']), (1, 50000, 100000))

    def test_screens_get_the_limit_and_label(self):
        klass, enrollment = self._enroll('집중성장 토-오후반')
        preview = self.client.get(reverse('class_modal_invoice_preview', args=[klass.pk]),
                                  {'student_id': enrollment.student_id, 'due_date': '2026-11-30'}).json()
        self.assertEqual((preview['absence_limit'], preview['absence_deduction']), (1, 50000))
        inv = TuitionInvoice.objects.create(student=enrollment.student, school_class=klass, due_date=self.due, amount=150000,
                                            base_amount=200000, absence_count=3, absence_deduction=50000)
        self.assertEqual(inv.absence_label, '결석 3회 중 1회 차감')
        inv.absence_deduction = 150000   # 상한이 없던 때의 청구서는 횟수만
        self.assertEqual(inv.absence_label, '결석 3회')

    def test_recalc_applies_limit_to_unpaid_invoice(self):
        klass, enrollment = self._enroll('집중성장 토-오후반')
        count = compute_invoice_amounts(klass, enrollment, self.due)['absence_count']
        inv = TuitionInvoice.objects.create(student=enrollment.student, school_class=klass, due_date=self.due,
                                            amount=100000, base_amount=200000, absence_count=2, absence_deduction=100000)
        self.client.post(reverse('tuition_invoice_bulk_action'), {'bulk_action': 'recalc', 'invoice_ids': [inv.id]})
        inv.refresh_from_db()
        self.assertEqual((inv.absence_count, inv.absence_deduction, inv.amount), (count, 50000, 150000))

    def test_matching_class_drops_to_one_from_january_invoice(self):
        klass, enrollment = self._enroll('AI로봇코딩 맞춤성장 토요반A', 140000)
        for due, limit in ((datetime.date(2026, 12, 31), 2), (datetime.date(2027, 1, 31), 1), (datetime.date(2027, 3, 31), 1)):
            calc = compute_invoice_amounts(klass, enrollment, due)
            self.assertEqual((klass.absence_limit_on(due), calc['absence_deduction']), (limit, 35000 * limit), due)
        extra = compute_invoice_amounts(klass, enrollment, datetime.date(2027, 1, 31), extra=('결석차감', 0, 3))
        self.assertEqual(extra['extra_absence_count'], 1)

    def test_previous_month_summary_for_modals(self):
        klass, enrollment = self._enroll('집중성장 토-오후반')
        ClassAttendance.objects.create(enrollment=enrollment, date=datetime.date(2026, 10, 17), is_present=True)
        inv = TuitionInvoice.objects.create(student=enrollment.student, school_class=klass, due_date=self.due, amount=150000,
                                            base_amount=200000, absence_count=3, absence_deduction=50000)
        a = self.client.get(reverse('tuition_invoice_attendance_summary', args=[inv.id])).json()['attendance']
        self.assertEqual((a['month'], a['total'], a['attended'], a['absent']), (10, a['attended'] + a['absent'], 1, a['absent']))
        self.assertEqual(a['attended_dates'], ['10/17'])
        self.assertEqual(len(a['absent_dates']), a['absent'])
        preview = self.client.get(reverse('class_modal_invoice_preview', args=[klass.pk]),
                                  {'student_id': enrollment.student_id, 'due_date': '2026-11-30'}).json()
        self.assertEqual(preview['prev_attendance'], a)
        enrollment.delete()
        self.assertIsNone(self.client.get(reverse('tuition_invoice_attendance_summary', args=[inv.id])).json()['attendance'])
        self.client.force_login(inv.student)
        self.assertEqual(self.client.get(reverse('tuition_invoice_attendance_summary', args=[inv.id])).status_code, 302)

    def test_intensive_class_has_no_deduction_from_january_invoice(self):
        klass, enrollment = self._enroll('AI로봇코딩 집중성장 토-오후반')
        jan = datetime.date(2027, 1, 31)
        self.assertEqual((klass.absence_limit_on(datetime.date(2026, 12, 31)), klass.absence_limit_on(jan)), (1, 0))
        calc = compute_invoice_amounts(klass, enrollment, jan, extra=('결석차감', 0, 2))
        self.assertGreater(calc['absence_count'], 0)   # 결석 횟수는 기록한다
        self.assertEqual((calc['absence_deduction'], calc['extra_discount_amount'], calc['extra_absence_count'], calc['amount']),
                         (0, 0, 0, 200000))
        preview = self.client.get(reverse('class_modal_invoice_preview', args=[klass.pk]),
                                  {'student_id': enrollment.student_id, 'due_date': '2027-01-31'}).json()
        self.assertEqual(preview['absence_limit'], 0)   # null(제한 없음)과 구별해 보낸다
        inv = TuitionInvoice.objects.create(student=enrollment.student, school_class=klass, due_date=jan, amount=150000,
                                            base_amount=200000, absence_count=2, absence_deduction=50000)
        page = self.client.get(reverse('tuition_admin_dashboard'), {'year': 2027, 'month': 1})
        self.assertContains(page, 'data-limit="0"')
        self.client.post(reverse('tuition_invoice_bulk_action'), {'bulk_action': 'recalc', 'invoice_ids': [inv.id]})
        inv.refresh_from_db()
        self.assertEqual((inv.absence_deduction, inv.amount), (0, 200000))

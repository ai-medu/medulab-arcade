import datetime

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import AbsencePolicyConsent, ClassEnrollment, ParentChildLink, SchoolClass, TuitionInvoice

TITLE = '결석·보강 안내'


class AbsencePolicyNoticeTests(TestCase):
    def setUp(self):
        self.kid = User.objects.create_user('kid', password='x')

    def invoice(self, class_name, due):
        klass = SchoolClass.objects.create(name=class_name, tuition_fee=200000, monthly_sessions=4)
        ClassEnrollment.objects.create(school_class=klass, student=self.kid)
        invoice = TuitionInvoice.objects.create(student=self.kid, school_class=klass, amount=200000, base_amount=200000, due_date=due)
        invoice.ensure_pay_token()
        return invoice

    def pay_page(self, invoice):
        return self.client.get(reverse('tuition_pay_public', args=[invoice.pay_token]))

    def test_payment_link_shows_rule_of_that_class_only(self):
        res = self.pay_page(self.invoice('AI로봇코딩 집중성장 토-오후반', datetime.date(2026, 12, 31)))
        self.assertContains(res, TITLE)
        self.assertContains(res, '<strong>차감은 없어요</strong>')
        self.assertContains(res, '수업 시간이 2배인 과정')
        self.assertContains(res, '수강중인 수업 : AI로봇코딩 집중성장반')
        self.assertNotContains(res, '수업비부터 바뀌어요')
        self.assertNotContains(res, '최대 1회 차감')

    @override_settings(PORTONE_STORE_ID='store-test')
    def test_notice_comes_below_the_payment_buttons(self):
        for name, due in (('AI로봇코딩 맞춤성장 토요반A', datetime.date(2026, 12, 31)),):
            html = self.pay_page(self.invoice(name, due)).content.decode()
            self.assertLess(html.index('data-method="TRANSFER"'), html.index(TITLE + '</h2>'))

    def test_matching_class_rule_is_highlighted(self):
        res = self.pay_page(self.invoice('AI로봇코딩 맞춤성장 토요반A', datetime.date(2027, 1, 31)))
        for words in ('보강이 우선', '최대 1회 차감', '결석한 달 안'):
            self.assertContains(res, f'<strong>{words}</strong>')
        self.assertNotContains(res, '집중성장반</dt>')

    def test_batch_payment_shows_both_rules(self):
        self.invoice('AI로봇코딩 맞춤성장 토요반A', datetime.date(2026, 11, 30))
        latest = self.invoice('AI로봇코딩 집중성장 토-오후반', datetime.date(2026, 12, 31))
        parent = User.objects.create_user('mom', password='x')
        profile = parent.profile
        profile.user_type, profile.is_approved, profile.onboarding_complete = 'medulab_parent', True, True
        profile.save()
        ParentChildLink.objects.create(parent=parent, child=self.kid)
        pages = [self.pay_page(latest)]
        self.client.force_login(parent)
        pages.append(self.client.get(reverse('tuition_batch_checkout')))
        for res in pages:
            self.assertTemplateUsed(res, 'arcade/tuition_batch_checkout.html')
            self.assertContains(res, '<dt>수강중인 수업 : AI로봇코딩 맞춤성장반</dt>')
            self.assertContains(res, '<dt>수강중인 수업 : AI로봇코딩 집중성장반</dt>')
            self.assertContains(res, TITLE + '</h2>', count=1)

    def test_other_classes_have_no_notice(self):
        res = self.pay_page(self.invoice('AI로봇코딩 융합성장 월수반', datetime.date(2026, 12, 31)))
        self.assertNotContains(res, TITLE)

class DecemberLineTests(TestCase):
    setUp = AbsencePolicyNoticeTests.setUp
    invoice = AbsencePolicyNoticeTests.invoice
    pay_page = AbsencePolicyNoticeTests.pay_page
    LINE = '<dd class="until">※ 2026년 12월 청구서까지는 결석 차감이 적용돼요.</dd>'

    def test_matching_class_line_only_on_december_invoices(self):
        line = '<dd class="until">※ 2026년 12월 청구서까지는 결석 차감이 적용돼요.</dd>'
        cases = (('AI로봇코딩 맞춤성장 토요반A', datetime.date(2026, 12, 31), 1),
                 ('AI로봇코딩 맞춤성장 토요반B', datetime.date(2027, 1, 31), 0),
                 ('AI로봇코딩 융합성장 월수반', datetime.date(2026, 12, 31), 0))
        for number, (name, due, count) in enumerate(cases):
            self.kid = User.objects.create_user(f'matching{number}', password='x')
            self.assertContains(self.pay_page(self.invoice(name, due)), line, count=count)

    def test_only_on_december_invoices_of_intensive_class(self):
        cases = (('AI로봇코딩 집중성장 토-오후반', datetime.date(2026, 12, 31), 1),
                 ('AI로봇코딩 집중성장 화요반', datetime.date(2027, 1, 31), 0),
                 ('AI로봇코딩 융합성장 화목반', datetime.date(2026, 12, 31), 0))
        for name, due, count in cases:
            self.kid = User.objects.create_user(f'kid{due.month}{count}{len(name)}', password='x')
            self.assertContains(self.pay_page(self.invoice(name, due)), self.LINE, count=count)


class AbsencePolicyConsentTests(TestCase):
    setUp = AbsencePolicyNoticeTests.setUp
    invoice = AbsencePolicyNoticeTests.invoice
    pay_page = AbsencePolicyNoticeTests.pay_page

    def agree_by_link(self, invoice):
        return self.client.post(reverse('tuition_pay_public_consent', args=[invoice.pay_token]))

    def test_unchecked_until_agreed_then_stays_checked_on_later_invoices(self):
        first = self.invoice('AI로봇코딩 맞춤성장 토요반A', datetime.date(2026, 12, 31))
        res = self.pay_page(first)
        self.assertContains(res, '<input type="checkbox" id="absenceAgree">')
        self.assertContains(res, 'var agreed = false')
        self.assertEqual(self.agree_by_link(first).status_code, 200)
        self.assertEqual(self.agree_by_link(first).status_code, 200)   # 두 번 눌러도 기록은 하나
        self.assertEqual(AbsencePolicyConsent.objects.count(), 1)
        later = TuitionInvoice.objects.create(student=self.kid, school_class=first.school_class, amount=140000,
                                              due_date=datetime.date(2027, 1, 31))
        later.ensure_pay_token()
        TuitionInvoice.objects.filter(pk=first.pk).update(status=TuitionInvoice.STATUS_PAID)
        res = self.pay_page(later)
        self.assertContains(res, 'id="absenceAgree" checked disabled')
        self.assertContains(res, 'var agreed = true')

    def test_another_class_kind_or_new_version_asks_again(self):
        self.agree_by_link(self.invoice('AI로봇코딩 맞춤성장 토요반A', datetime.date(2026, 11, 30)))
        intensive = self.invoice('AI로봇코딩 집중성장 토-오후반', datetime.date(2026, 12, 31))
        self.assertContains(self.pay_page(intensive), 'var agreed = false')   # 이전 미납과 합쳐진 화면
        self.agree_by_link(intensive)
        self.assertContains(self.pay_page(intensive), 'var agreed = true')
        self.assertEqual(AbsencePolicyConsent.objects.count(), 2)
        AbsencePolicyConsent.objects.update(version=AbsencePolicyConsent.VERSION - 1)
        self.assertContains(self.pay_page(intensive), 'var agreed = false')

    def test_logged_in_parent_can_agree_only_for_own_child(self):
        mine = self.invoice('AI로봇코딩 맞춤성장 토요반A', datetime.date(2026, 12, 31))
        parent = User.objects.create_user('mom', password='x')
        stranger = User.objects.create_user('other', password='x')
        ParentChildLink.objects.create(parent=parent, child=self.kid)
        url = reverse('tuition_policy_consent')
        self.assertEqual(self.client.post(url, {'invoice': mine.id}).status_code, 302)
        self.client.force_login(stranger)
        self.assertEqual(self.client.post(url, {'invoice': mine.id}).status_code, 404)
        self.assertFalse(AbsencePolicyConsent.objects.exists())
        self.client.force_login(parent)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {'invoice': mine.id}).status_code, 200)
        self.assertEqual(AbsencePolicyConsent.objects.get().agreed_by, parent)

    def test_wrong_link_records_nothing_and_other_classes_need_no_consent(self):
        self.assertEqual(self.client.post(reverse('tuition_pay_public_consent', args=['nope'])).status_code, 404)
        other = self.invoice('AI로봇코딩 융합성장 월수반', datetime.date(2026, 12, 31))
        self.assertNotContains(self.pay_page(other), 'absenceAgree')
        self.agree_by_link(other)
        self.assertFalse(AbsencePolicyConsent.objects.exists())

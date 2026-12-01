import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import ClassEnrollment, ParentChildLink, SchoolClass, TuitionInvoice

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
        self.assertContains(res, '결석에 따른 수업비 차감은 없어요')
        self.assertContains(res, '2027년 1월 수업비부터 바뀌어요')
        self.assertNotContains(res, '최대 1회 차감')

    def test_after_the_change_it_is_shown_as_current_rule(self):
        res = self.pay_page(self.invoice('AI로봇코딩 맞춤성장 토요반A', datetime.date(2027, 1, 31)))
        self.assertContains(res, '최대 1회 차감')
        self.assertNotContains(res, '수업비부터 바뀌어요')
        self.assertNotContains(res, '<dt>집중성장반</dt>')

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
            self.assertContains(res, '<dt>맞춤성장반</dt>')
            self.assertContains(res, '<dt>집중성장반</dt>')
            self.assertContains(res, TITLE + '</h2>', count=1)

    def test_other_classes_have_no_notice(self):
        res = self.pay_page(self.invoice('AI로봇코딩 융합성장 월수반', datetime.date(2026, 12, 31)))
        self.assertNotContains(res, TITLE)

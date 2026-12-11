import datetime
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from arcade.models import (
    NavItem, ParentChildLink, SpecialLecture, SpecialLectureCoupon, SpecialLectureParticipant,
    SpecialLectureReservation,
)
import time
from django.core import signing
from django.core.cache import cache
from arcade.special_lecture import available_coupon, compute_pricing, grant_welcome_coupon


def apply_extras():
    """신청 폼의 개인정보 동의 + 스팸 방지 토큰(10초 전에 열린 화면)"""
    return {'privacy': '1', 'form_token': signing.dumps(int(time.time()) - 10, salt='special-form')}


def make_lecture(**kwargs):
    cache.clear()   # 신청 횟수 제한이 테스트끼리 영향을 주지 않도록
    defaults = dict(title='AI 특강', lecture_at=timezone.now() + datetime.timedelta(days=7),
                    base_price=20000, friend_discount=10000, capacity=0)
    defaults.update(kwargs)
    return SpecialLecture.objects.create(**defaults)


def make_member(name, user_type='general', approved=True):
    user = User.objects.create_user(name, password='x', email=f'{name}@example.com')
    user.profile.user_type = user_type
    user.profile.is_approved = approved
    user.profile.real_name = name
    user.profile.phone_number = '01012345678'
    user.profile.save()
    return user


class PricingTests(TestCase):
    def setUp(self):
        self.lecture = make_lecture()

    def _p(self, n, free=False):
        return [{'name': f'학생{i}', 'free': free, 'is_friend': i > 0} for i in range(n)]

    def test_single_pays_base_price(self):
        rows, total, discount, coupon = compute_pricing(self.lecture, self._p(1))
        self.assertEqual((total, discount, coupon), (20000, 0, False))

    def test_friend_chance_discounts_each(self):
        rows, total, discount, _ = compute_pricing(self.lecture, self._p(2))
        self.assertEqual([r['price'] for r in rows], [10000, 10000])
        self.assertEqual((total, discount), (20000, 20000))

    def test_coupon_makes_first_paying_participant_free(self):
        rows, total, discount, used = compute_pricing(self.lecture, self._p(2), coupon=object())
        self.assertEqual([r['price'] for r in rows], [0, 10000])
        self.assertTrue(used)
        _, total, _, used = compute_pricing(self.lecture, self._p(1), coupon=object())
        self.assertEqual((total, used), (0, True))

    def test_referral_friend_alone_gets_discount(self):
        rows, total, discount, _ = compute_pricing(self.lecture, self._p(1), referral=True)
        self.assertEqual((rows[0]['price'], rows[0]['note'], total), (10000, '친구 할인', 10000))

    def test_referral_and_togetherness_do_not_stack(self):
        rows, total, _, _ = compute_pricing(self.lecture, self._p(2), referral=True)
        self.assertEqual([r['price'] for r in rows], [10000, 10000])

    def test_free_member_child_with_friend(self):
        people = [{'name': '아이', 'free': True, 'is_friend': False}, {'name': '친구', 'free': False, 'is_friend': True}]
        rows, total, _, _ = compute_pricing(self.lecture, people)
        self.assertEqual([r['price'] for r in rows], [0, 10000])


class CouponTests(TestCase):
    def test_grant_once(self):
        user = make_member('coup1')
        self.assertIsNotNone(grant_welcome_coupon(user))
        self.assertIsNone(grant_welcome_coupon(user))
        self.assertEqual(SpecialLectureCoupon.objects.filter(user=user).count(), 1)

    def test_signup_grants_coupon(self):
        res = self.client.post(reverse('signup'), {
            'real_name': '가입자', 'birth_date': '1990.01.01', 'username': 'newbie1', 'phone_number': '01012345678',
            'email': 'newbie1@example.com', 'password1': 'Str0ng!pass9', 'password2': 'Str0ng!pass9',
            'user_type': 'general', 'signup_source': '블로그', 'signup_reason': '궁금해서'})
        self.assertEqual(res.status_code, 302)
        self.assertTrue(SpecialLectureCoupon.objects.filter(user__username='newbie1').exists())

    def test_social_onboarding_grants_coupon(self):
        user = make_member('soc1')
        user.profile.onboarding_complete = False
        user.profile.save()
        self.client.force_login(user)
        res = self.client.post(reverse('social_onboarding'), {
            'real_name': '소셜', 'birth_date': '1990.01.01', 'phone_number': '01012345678', 'email': 'soc1@example.com',
            'user_type': 'general', 'signup_source': '블로그', 'signup_reason': 'x'})
        self.assertEqual(res.status_code, 302)
        self.assertTrue(SpecialLectureCoupon.objects.filter(user=user).exists())


class ApplyFlowTests(TestCase):
    def setUp(self):
        patcher = mock.patch('arcade.special_lecture._spawn')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lecture = make_lecture()
        self.apply_url = reverse('special_lecture_apply', args=[self.lecture.pk])
        self.guest = {'p_name': '김학생', 'p_school': '한빛초', 'p_grade': '4학년', 'p_birth': '2016.03.15', 'applicant_name': '김보호', 'phone': '010-1234-5678', **apply_extras()}

    def test_pages_render(self):
        self.assertContains(self.client.get(reverse('special_lecture_list')), 'AI 특강')
        res = self.client.get(reverse('special_lecture_detail', args=[self.lecture.pk]))
        self.assertContains(res, '20,000원')
        self.assertContains(res, '친구 할인')

    def test_guest_applies_and_goes_to_checkout(self):
        res = self.client.post(self.apply_url, self.guest)
        reservation = SpecialLectureReservation.objects.get()
        self.assertRedirects(res, reverse('special_checkout', args=[reservation.token]), fetch_redirect_response=False)
        self.assertEqual((reservation.status, reservation.amount, reservation.phone), ('pending', 20000, '01012345678'))
        self.assertIsNone(reservation.applicant)
        self.assertContains(self.client.get(reverse('special_checkout', args=[reservation.token])), '20,000원')

    def test_guest_with_friend_pays_10000_each(self):
        self.client.post(self.apply_url, dict(self.guest, f_name=['친구'], f_school=['한빛초'], f_grade=['4학년'], f_birth=['2016.05.05']))
        reservation = SpecialLectureReservation.objects.get()
        self.assertEqual(reservation.amount, 20000)
        self.assertEqual(sorted(reservation.participants.values_list('price', flat=True)), [10000, 10000])

    def test_validation_errors(self):
        self.client.post(self.apply_url, dict(self.guest, phone='12'))
        self.client.post(self.apply_url, dict(self.guest, p_name=''))
        self.assertFalse(SpecialLectureReservation.objects.exists())

    def test_member_with_coupon_books_free(self):
        user = make_member('coupuser')
        grant_welcome_coupon(user)
        self.client.force_login(user)
        res = self.client.post(self.apply_url, dict(self.guest, use_coupon='1'))
        reservation = SpecialLectureReservation.objects.get()
        self.assertEqual((reservation.status, reservation.amount), ('confirmed', 0))
        self.assertRedirects(res, reverse('special_reservation', args=[reservation.token]), fetch_redirect_response=False)
        self.assertIsNone(available_coupon(user))   # 쿠폰은 한 번만

    def test_coupon_not_usable_by_guest(self):
        self.client.post(self.apply_url, dict(self.guest, use_coupon='1'))
        self.assertEqual(SpecialLectureReservation.objects.get().amount, 20000)

    def test_coupon_returned_when_reservation_canceled(self):
        user = make_member('coupuser2')
        grant_welcome_coupon(user)
        self.client.force_login(user)
        self.client.post(self.apply_url, dict(self.guest, use_coupon='1'))
        admin = make_member('adm20')
        admin.is_staff = True
        admin.save()
        self.client.force_login(admin)
        reservation = SpecialLectureReservation.objects.get()
        self.client.post(reverse('special_admin_cancel', args=[reservation.pk]))
        self.assertIsNotNone(available_coupon(user))

    def test_capacity_limit(self):
        limited = make_lecture(title='소규모', capacity=1)
        url = reverse('special_lecture_apply', args=[limited.pk])
        self.client.post(url, self.guest)
        self.client.post(url, dict(self.guest, p_name='다른학생'))
        statuses = sorted(SpecialLectureReservation.objects.filter(lecture=limited).values_list('status', flat=True))
        self.assertEqual(statuses, ['pending', 'waitlist'])   # 정원이 차면 두 번째는 대기 신청
        self.assertTrue(limited.is_full)
        self.assertEqual(limited.seats_taken(), 1)   # 대기 신청은 자리를 차지하지 않는다

    def test_closed_lecture_rejects(self):
        closed = make_lecture(title='닫힘', registration_open=False)
        self.client.post(reverse('special_lecture_apply', args=[closed.pk]), self.guest)
        self.assertFalse(SpecialLectureReservation.objects.exists())


class MedulabParentTests(TestCase):
    def setUp(self):
        patcher = mock.patch('arcade.special_lecture._spawn')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lecture = make_lecture()
        self.parent = make_member('mparent', 'medulab_parent')
        self.parent.profile.children_info = [{'name': '정해준', 'birth_date': '20130903', 'school': '해솔초', 'grade': '5'}]
        self.parent.profile.save()
        self.kid = make_member('kidx', 'medulab_member')
        self.kid.profile.real_name = '박지우'
        self.kid.profile.save()
        ParentChildLink.objects.create(parent=self.parent, child=self.kid)
        self.client.force_login(self.parent)
        self.apply_url = reverse('special_lecture_apply', args=[self.lecture.pk])
        self.base = {'applicant_name': '학부모', 'phone': '01099998888', **apply_extras()}

    def test_detail_lists_children(self):
        res = self.client.get(reverse('special_lecture_detail', args=[self.lecture.pk]))
        self.assertContains(res, '박지우')
        self.assertContains(res, '정해준')

    def test_children_join_free_and_confirmed(self):
        self.client.post(self.apply_url, dict(self.base, child=[f'u{self.kid.id}', 'i0']))
        reservation = SpecialLectureReservation.objects.get()
        self.assertEqual((reservation.status, reservation.amount), ('confirmed', 0))
        self.assertEqual(reservation.participants.count(), 2)
        self.assertEqual(reservation.participants.filter(student=self.kid).count(), 1)

    def test_need_to_pick_a_child(self):
        self.client.post(self.apply_url, self.base)
        self.assertFalse(SpecialLectureReservation.objects.exists())

    def test_friend_pays_discounted_price(self):
        self.client.post(self.apply_url, dict(self.base, child=[f'u{self.kid.id}'], f_name=['친구'], f_school=['한빛초'], f_grade=['3학년'], f_birth=['2017.01.01']))
        reservation = SpecialLectureReservation.objects.get()
        self.assertEqual((reservation.status, reservation.amount), ('pending', 10000))

    def test_unapproved_medulab_parent_is_not_free(self):
        self.parent.profile.is_approved = False
        self.parent.profile.save()
        self.client.post(self.apply_url, dict(self.base, child=[f'u{self.kid.id}'], p_name='아이', p_school='한빛초', p_grade='3학년', p_birth='2017.02.02'))
        self.assertEqual(SpecialLectureReservation.objects.get().amount, 20000)


@override_settings(PORTONE_API_SECRET='secret', PORTONE_STORE_ID='store')
class VerifyTests(TestCase):
    def setUp(self):
        patcher = mock.patch('arcade.special_lecture._spawn')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lecture = make_lecture()
        self.reservation = SpecialLectureReservation.objects.create(
            lecture=self.lecture, applicant_name='김보호', phone='01012345678', amount=20000)
        SpecialLectureParticipant.objects.create(reservation=self.reservation, name='김학생', price=20000)
        self.url = reverse('special_verify', args=[self.reservation.token])

    def _paid(self, total):
        class Resp:
            status_code = 200

            def json(self_inner):
                return {'status': 'PAID', 'amount': {'total': total}, 'method': {'type': 'PaymentMethodCard'}}
        return mock.patch('requests.get', return_value=Resp())

    def test_verify_confirms_reservation(self):
        with self._paid(20000):
            res = self.client.post(self.url)
        self.assertTrue(res.json()['ok'])
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, 'confirmed')
        self.assertIsNotNone(self.reservation.paid_at)

    def test_amount_mismatch_rejected(self):
        with self._paid(1000):
            res = self.client.post(self.url)
        self.assertEqual(res.status_code, 400)
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, 'pending')

    def test_checkout_and_result_pages(self):
        self.assertContains(self.client.get(reverse('special_checkout', args=[self.reservation.token])), '결제 금액')
        self.assertContains(self.client.get(reverse('special_reservation', args=[self.reservation.token])), '결제를 마치면')

    def test_unknown_token_404(self):
        self.assertEqual(self.client.get(reverse('special_reservation', args=['nope'])).status_code, 404)


class AdminAndNavTests(TestCase):
    def test_nav_item_under_learning(self):
        item = NavItem.objects.get(url_name='special_lecture_list')
        self.assertEqual((item.section, item.name), ('learning', '메듀랩 특강클래스'))
        self.assertTrue(item.is_accent)
        names = list(NavItem.objects.filter(section='learning').order_by('order', 'id').values_list('url_name', flat=True))
        self.assertEqual(names.index('special_lecture_list'), names.index('student_course_list') + 1)   # 교육프로그램 바로 다음

    def test_admin_pages_staff_only(self):
        self.assertEqual(self.client.get(reverse('special_admin_list')).status_code, 302)
        admin = make_member('adm21')
        admin.is_staff = True
        admin.save()
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse('special_admin_list')).status_code, 200)
        res = self.client.post(reverse('special_admin_create'), {
            'title': '새 특강', 'lecture_at': '2030-01-01T14:00', 'capacity': 10, 'base_price': 20000,
            'friend_discount': 10000, 'registration_open': 'on', 'is_active': 'on'})
        self.assertEqual(res.status_code, 302)
        lecture = SpecialLecture.objects.get(title='새 특강')
        self.assertContains(self.client.get(f"{reverse('special_admin_list')}?lecture={lecture.pk}"), '새 특강')



class AdminDeleteAndSeedTests(TestCase):
    def _admin(self):
        admin = make_member('adm30')
        admin.is_staff = True
        admin.save()
        self.client.force_login(admin)

    def test_november_lecture_seeded(self):
        lecture = SpecialLecture.objects.get(title='AI 활용 나만의 머그컵 만들기')
        local = timezone.localtime(lecture.lecture_at)
        self.assertEqual((local.month, local.day, local.hour, local.minute), (11, 21, 13, 0))
        self.assertIn('화개중앙로 51', lecture.location)

    def test_delete_lecture_without_reservations(self):
        self._admin()
        lecture = make_lecture(title='지울 특강')
        self.client.post(reverse('special_admin_delete', args=[lecture.pk]))
        self.assertFalse(SpecialLecture.objects.filter(pk=lecture.pk).exists())

    def test_delete_blocked_with_live_reservation_but_allowed_after_cancel(self):
        self._admin()
        lecture = make_lecture(title='예약 있는 특강')
        reservation = SpecialLectureReservation.objects.create(lecture=lecture, applicant_name='a', phone='01012345678', amount=20000)
        self.client.post(reverse('special_admin_delete', args=[lecture.pk]))
        self.assertTrue(SpecialLecture.objects.filter(pk=lecture.pk).exists())
        self.client.post(reverse('special_admin_cancel', args=[reservation.pk]))
        self.client.post(reverse('special_admin_delete', args=[lecture.pk]))
        self.assertFalse(SpecialLecture.objects.filter(pk=lecture.pk).exists())

    def test_delete_requires_staff_and_post(self):
        lecture = make_lecture(title='보호 특강')
        self.client.post(reverse('special_admin_delete', args=[lecture.pk]))
        self.assertTrue(SpecialLecture.objects.filter(pk=lecture.pk).exists())
        self._admin()
        self.assertEqual(self.client.get(reverse('special_admin_delete', args=[lecture.pk])).status_code, 405)


class FriendDiscountAndDisplayTests(TestCase):
    def setUp(self):
        patcher = mock.patch('arcade.special_lecture._spawn')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lecture = make_lecture()
        self.url = reverse('special_lecture_apply', args=[self.lecture.pk])
        self.guest = {'p_name': '김학생', 'p_school': '한빛초', 'p_grade': '4학년', 'p_birth': '2016.03.15', 'applicant_name': '김보호', 'phone': '01012345678', **apply_extras()}

    def test_referral_friend_name_discounts_when_verified(self):
        friend = make_member('friendstudent', 'medulab_member')
        friend.profile.real_name = '이메듀'
        friend.profile.save()
        self.client.post(self.url, dict(self.guest, referral_friend='이메듀'))
        reservation = SpecialLectureReservation.objects.get()
        self.assertEqual((reservation.amount, reservation.referral_friend), (10000, '이메듀'))
        admin = make_member('adm40')
        admin.is_staff = True
        admin.save()
        self.client.force_login(admin)
        res = self.client.get(f"{reverse('special_admin_list')}?lecture={self.lecture.pk}")
        self.assertContains(res, '재원생 확인됨')

    def test_unverified_friend_blocks_application_with_message(self):
        res = self.client.post(self.url, dict(self.guest, referral_friend='없는친구'), follow=True)
        self.assertFalse(SpecialLectureReservation.objects.exists())
        self.assertContains(res, '메듀랩 재원생으로 확인되지 않았어요')

    def test_friend_check_only_matches_approved_medulab_students(self):
        other = make_member('plainperson', 'general')
        other.profile.real_name = '일반인'
        other.profile.save()
        self.assertEqual(self.client.get(reverse('special_check_friend'), {'name': '일반인'}).json(), {'verified': False})
        student = make_member('realstudent', 'medulab_member')
        student.profile.real_name = '박 재원'
        student.profile.save()
        self.assertTrue(self.client.get(reverse('special_check_friend'), {'name': '박재원'}).json()['verified'])
        self.assertTrue(self.client.get(reverse('special_check_friend'), {'name': ' 박 재원 '}).json()['verified'])
        self.assertFalse(self.client.get(reverse('special_check_friend'), {'name': ''}).json()['verified'])

    def test_friend_check_is_throttled(self):
        from django.core.cache import cache
        cache.clear()
        codes = [self.client.get(reverse('special_check_friend'), {'name': f'n{i}'}).status_code for i in range(32)]
        self.assertEqual(codes[:30], [200] * 30)
        self.assertEqual(codes[30], 429)
        cache.clear()

    def test_detail_layout_and_wording(self):
        self.lecture.end_time = datetime.time(14, 30)
        self.lecture.location = '메듀랩 5층'
        self.lecture.save()
        res = self.client.get(reverse('special_lecture_detail', args=[self.lecture.pk]))
        for text in ('📅 일시', '👥 모집 인원', '📍 장소', '14:30', '회원가입 시', '쿠폰 증정', '친구 할인'):
            self.assertContains(res, text)
        self.assertNotContains(res, '친구 찬스')

    def test_list_wording_and_emoji_thumbnail(self):
        self.lecture.thumb_emoji = '☕'
        self.lecture.save()
        res = self.client.get(reverse('special_lecture_list'))
        self.assertContains(res, '특별한 특강이에요')
        self.assertNotContains(res, '특별한 1회 특강')
        self.assertContains(res, 'class="sp-emoji">☕')

    def test_seeded_lecture_has_content_without_duplicate_schedule(self):
        lecture = SpecialLecture.objects.get(title='AI 활용 나만의 머그컵 만들기')
        self.assertIn('머그컵', lecture.description)
        self.assertNotIn('일시', lecture.description)
        self.assertNotIn('장소', lecture.description)
        self.assertEqual((lecture.end_time.hour, lecture.end_time.minute), (14, 30))
        self.assertEqual(lecture.thumb_emoji, '☕')


class SpecialLookupMemberTests(TestCase):
    def setUp(self):
        from django.utils import timezone
        from .models import SpecialLecture, SpecialLectureReservation
        self.lecture = SpecialLecture.objects.create(title='트리 만들기', lecture_at=timezone.now())
        self.me = User.objects.create_user('me', password='x')
        other = User.objects.create_user('other', password='x')
        make = lambda u, name: SpecialLectureReservation.objects.create(
            lecture=self.lecture, applicant=u, applicant_name=name, phone='01011112222',
            token=name, portone_payment_id=name)
        make(self.me, 'mine-token')
        make(other, 'other-token')

    def test_member_sees_own_reservation_without_searching(self):
        self.client.force_login(self.me)
        res = self.client.get(reverse('special_lookup'))
        self.assertContains(res, 'mine-token')
        self.assertNotContains(res, 'other-token')

    def test_anonymous_gets_search_form_only(self):
        res = self.client.get(reverse('special_lookup'))
        self.assertContains(res, 'name="applicant_name"')
        self.assertNotContains(res, 'mine-token')


class LegacyHostRedirectTests(TestCase):
    def test_old_host_get_is_redirected_to_main_domain(self):
        res = self.client.get('/special/?a=1', HTTP_HOST='medulab.steam-making.com')
        self.assertEqual(res.status_code, 301)
        self.assertEqual(res['Location'], 'https://medulab.kr/special/?a=1')

    def test_post_api_and_main_host_untouched(self):
        old = 'medulab.steam-making.com'
        self.assertNotEqual(self.client.post('/special/lookup/', {}, HTTP_HOST=old).status_code, 301)
        self.assertNotEqual(self.client.get('/api/nothing/', HTTP_HOST=old).status_code, 301)
        self.assertEqual(self.client.get('/special/', HTTP_HOST='medulab.kr').status_code, 200)

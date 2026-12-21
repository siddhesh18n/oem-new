from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .models import LoginOTP, UserProfile
from .services.twilio_otp import (
    mask_phone_number,
    normalize_phone_number,
    send_otp_sms,
)

TWILIO_SETTINGS = {
    'TWILIO_ACCOUNT_SID': 'AC' + '0' * 32,
    'TWILIO_API_KEY_SID': 'SK' + '1' * 32,
    'TWILIO_API_KEY_SECRET': 'secret',
    'TWILIO_AUTH_TOKEN': '',
    'TWILIO_PHONE_NUMBER': '+12025550123',
    'TWILIO_MESSAGING_SERVICE_SID': '',
    'TWILIO_DEFAULT_COUNTRY_CODE': '+91',
}


class PhoneNumberTests(SimpleTestCase):
    def test_local_indian_formats_are_normalized(self):
        for raw in ('9876543210', '09876543210', '+91 98765 43210', '919876543210'):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_phone_number(raw), '+919876543210')

    def test_invalid_numbers_are_rejected(self):
        for raw in ('', None, 'abc', '123'):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_phone_number(raw), '')

    def test_mask_hides_middle_digits(self):
        self.assertEqual(mask_phone_number('9876543210'), '+91******3210')


class TwilioServiceTests(SimpleTestCase):
    @override_settings(**TWILIO_SETTINGS)
    @patch('store.services.twilio_otp.requests.post')
    def test_sends_sms_with_api_key_credentials(self, mock_post):
        mock_post.return_value.status_code = 201
        mock_post.return_value.json.return_value = {'sid': 'SM123'}

        result = send_otp_sms('9876543210', '123456')

        self.assertTrue(result['sent'])
        self.assertEqual(result['sid'], 'SM123')
        args, kwargs = mock_post.call_args
        self.assertIn('AC' + '0' * 32, args[0])
        self.assertEqual(kwargs['data']['To'], '+919876543210')
        self.assertEqual(kwargs['data']['From'], '+12025550123')
        self.assertIn('123456', kwargs['data']['Body'])
        self.assertEqual(kwargs['auth'], ('SK' + '1' * 32, 'secret'))

    @override_settings(**TWILIO_SETTINGS)
    @patch('store.services.twilio_otp.requests.post')
    def test_twilio_errors_do_not_raise(self, mock_post):
        mock_post.return_value.status_code = 401
        mock_post.return_value.text = 'unauthorized'

        result = send_otp_sms('9876543210', '123456')

        self.assertFalse(result['sent'])
        self.assertEqual(result['reason'], 'http-401')

    def test_missing_configuration_is_reported(self):
        result = send_otp_sms('9876543210', '123456')

        self.assertFalse(result['sent'])
        self.assertEqual(result['reason'], 'not-configured')


@override_settings(**TWILIO_SETTINGS)
class LoginOtpViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='otp@example.com',
            email='otp@example.com',
            password='testpass123',
            first_name='Otp',
        )
        profile, _ = UserProfile.objects.get_or_create(user=self.user)
        profile.phone = '9876543210'
        profile.save(update_fields=['phone'])

    @patch('store.views.send_otp_sms')
    def test_otp_is_sent_to_profile_phone_and_email(self, mock_send_sms):
        mock_send_sms.return_value = {'sent': True, 'to': '+91******3210', 'sid': 'SM123'}

        response = self.client.post(reverse('login_otp'), {'email': 'OTP@example.com'})

        self.assertRedirects(response, reverse('verify_otp_login'))
        mock_send_sms.assert_called_once()
        self.assertEqual(mock_send_sms.call_args[0][0], '9876543210')
        self.assertEqual(self.client.session['otp_email'], 'otp@example.com')
        self.assertEqual(self.client.session['otp_phone'], '+91******3210')
        self.assertTrue(LoginOTP.objects.filter(email='otp@example.com').exists())

    @patch('store.views.send_otp_sms')
    def test_login_still_works_by_email_when_sms_fails(self, mock_send_sms):
        mock_send_sms.return_value = {'sent': False, 'reason': 'http-401'}

        response = self.client.post(reverse('login_otp'), {'email': 'otp@example.com'})

        self.assertRedirects(response, reverse('verify_otp_login'))
        self.assertEqual(self.client.session['otp_email'], 'otp@example.com')
        self.assertNotIn('otp_phone', self.client.session)

    @patch('store.views.send_otp_sms')
    def test_sms_is_skipped_without_a_profile_phone(self, mock_send_sms):
        self.user.profile.phone = ''
        self.user.profile.save(update_fields=['phone'])

        response = self.client.post(reverse('login_otp'), {'email': 'otp@example.com'})

        self.assertRedirects(response, reverse('verify_otp_login'))
        mock_send_sms.assert_not_called()

    def test_login_page_offers_email_or_mobile_field(self):
        response = self.client.get(reverse('login_otp'))

        self.assertContains(response, 'Email or Mobile Number')
        self.assertContains(response, 'name="identifier"')

    @patch('store.views.send_otp_sms')
    def test_login_accepts_a_registered_mobile_number(self, mock_send_sms):
        mock_send_sms.return_value = {'sent': True, 'to': '+91******3210', 'sid': 'SM123'}

        response = self.client.post(
            reverse('login_otp'),
            {'identifier': '098765 43210'},
        )

        self.assertRedirects(response, reverse('verify_otp_login'))
        self.assertEqual(self.client.session['otp_email'], 'otp@example.com')
        self.assertEqual(self.client.session['otp_phone'], '+91******3210')
        self.assertTrue(LoginOTP.objects.filter(email='otp@example.com').exists())

    @patch('store.views.send_otp_sms')
    def test_unknown_mobile_number_is_rejected(self, mock_send_sms):
        response = self.client.post(reverse('login_otp'), {'identifier': '9000000000'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No account found with this email or mobile number.')
        mock_send_sms.assert_not_called()

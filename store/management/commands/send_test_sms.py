from django.core.management.base import BaseCommand, CommandError

from store.services.twilio_otp import is_sms_configured, send_otp_sms


class Command(BaseCommand):
    help = 'Send a test login OTP SMS through Twilio to verify the configuration.'

    def add_arguments(self, parser):
        parser.add_argument('phone', help='Destination mobile number, e.g. +919876543210')
        parser.add_argument(
            '--otp',
            default='123456',
            help='OTP value to send (default: 123456)',
        )

    def handle(self, *args, **options):
        if not is_sms_configured():
            raise CommandError(
                'Twilio SMS is not configured. Set TWILIO_ACCOUNT_SID, API key/secret '
                '(or TWILIO_AUTH_TOKEN), and TWILIO_PHONE_NUMBER or '
                'TWILIO_MESSAGING_SERVICE_SID in .env.'
            )

        result = send_otp_sms(options['phone'], options['otp'])
        if result.get('sent'):
            self.stdout.write(self.style.SUCCESS(
                f"OTP SMS sent to {result.get('to')} (SID {result.get('sid') or 'n/a'})."
            ))
            return

        raise CommandError(f"Failed to send OTP SMS: {result.get('reason')}")

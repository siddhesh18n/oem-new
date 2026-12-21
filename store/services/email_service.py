import logging
from decimal import Decimal, ROUND_HALF_UP
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils.html import strip_tags

logger = logging.getLogger(__name__)


def _quantize(value):
    return value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def compute_gst_breakup(order):
    items_data = []
    total_taxable = Decimal('0.00')
    total_cgst = Decimal('0.00')
    total_sgst = Decimal('0.00')
    total_igst = Decimal('0.00')
    total_discount = Decimal('0.00')

    invoice = order.gst_invoices.first()

    for item in order.items.select_related('product', 'variant__color', 'variant__size'):
        line_total = item.price * item.quantity
        item_mrp = item.mrp if item.mrp else item.price
        item_discount = item.discount_amount
        if item_discount > 0:
            total_discount += item_discount
        taxable = item.taxable_value
        cgst = item.cgst_amount
        sgst = item.sgst_amount
        igst = item.igst_amount

        items_data.append({
            'item': item,
            'line_total': _quantize(line_total),
            'discount': item_discount,
            'taxable': taxable,
            'cgst': cgst,
            'sgst': sgst,
            'igst': igst,
            'hsn_code': item.hsn_code,
            'gst_rate': item.gst_rate,
        })

        total_taxable += taxable
        total_cgst += cgst
        total_sgst += sgst
        total_igst += igst

    total_taxable = _quantize(total_taxable)
    total_cgst = _quantize(total_cgst)
    total_sgst = _quantize(total_sgst)
    total_igst = _quantize(total_igst)
    total_discount = _quantize(total_discount)

    is_intrastate = invoice is not None and (
        invoice.seller_state_code == invoice.place_of_supply_state_code
    )
    total_taxable += order.shipping_taxable_value
    total_cgst += order.shipping_cgst_amount
    total_sgst += order.shipping_sgst_amount
    total_igst += order.shipping_igst_amount
    return items_data, total_taxable, total_cgst, total_sgst, total_igst, is_intrastate, total_discount


def _build_email_context(order):
    items_data, total_taxable, total_cgst, total_sgst, total_igst, is_intrastate, total_discount = compute_gst_breakup(order)

    user = order.user
    customer_name = user.get_full_name() or user.email
    customer_mobile = user.profile.phone if hasattr(user, 'profile') and user.profile.phone else ''

    shipping_lines = [part for part in [
        order.shipping_address,
        order.shipping_city,
        order.shipping_state,
        order.shipping_zipcode,
        order.shipping_country,
    ] if part]
    shipping_address = ', '.join(shipping_lines)

    return {
        'order': order,
        'invoice': order.gst_invoices.first(),
        'items_data': items_data,
        'customer_name': customer_name,
        'customer_email': user.email,
        'customer_mobile': customer_mobile,
        'shipping_address': shipping_address,
        'payment_method': 'Cashfree',
        'total_taxable': total_taxable,
        'total_cgst': total_cgst,
        'total_sgst': total_sgst,
        'total_igst': total_igst,
        'total_discount': total_discount,
        'is_intrastate': is_intrastate,
        'shipping_charge': order.shipping_charge,
        'shipping_hsn_code': order.shipping_hsn_code,
        'shipping_gst_rate': order.shipping_gst_rate,
        'shipping_taxable_value': order.shipping_taxable_value,
        'shipping_cgst_amount': order.shipping_cgst_amount,
        'shipping_sgst_amount': order.shipping_sgst_amount,
        'shipping_igst_amount': order.shipping_igst_amount,
        'store_name': 'OWNEATMART',
        'store_logo': settings.STATIC_URL + 'images/logo.png',
    }


def send_order_confirmation_email(order):
    try:
        context = _build_email_context(order)
        html_content = render_to_string('store/email/email_invoice.html', context)
        text_content = strip_tags(html_content)

        subject = f'Order Confirmed - Order #{order.order_number}'

        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[context['customer_email']],
        )
        email.attach_alternative(html_content, 'text/html')
        invoice = context.get('invoice')
        if invoice:
            invoice_html = render_to_string('store/invoice.html', {
                'order': order,
                'invoice': invoice,
                # Keep the customer's name/address/GSTIN out of the emailed copy.
                'show_customer_details': False,
            })
            email.attach(
                f'invoice_{invoice.invoice_number.replace("/", "-")}.html',
                invoice_html,
                'text/html',
            )
        email.send()

        logger.info('Order confirmation email sent for %s to %s', order.order_number, context['customer_email'])
    except Exception as e:
        logger.error('Failed to send order confirmation email for %s: %s', order.order_number, str(e), exc_info=True)


def send_store_allocation_email(order):
    try:
        store = order.assigned_store
        if not store:
            logger.warning('Order %s has no assigned store, skipping allocation email', order.order_number)
            return

        context = _build_email_context(order)
        context['store'] = store
        html_content = render_to_string('store/email/store_allocation_email.html', context)
        text_content = strip_tags(html_content)

        subject = f'Order #{order.order_number} Allocated to Store'

        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[context['customer_email']],
        )
        email.attach_alternative(html_content, 'text/html')
        email.send()

        logger.info('Store allocation email sent for %s to %s', order.order_number, context['customer_email'])
    except Exception as e:
        logger.error('Failed to send store allocation email for %s: %s', order.order_number, str(e), exc_info=True)


def send_store_notification_email(order):
    try:
        store = order.assigned_store
        if not store:
            logger.warning('Order %s has no assigned store, skipping store notification', order.order_number)
            return

        if not store.email:
            logger.warning('Store %s has no email, skipping store notification for order %s', store.store_id, order.order_number)
            return

        context = _build_email_context(order)
        context['store'] = store
        html_content = render_to_string('store/email/store_order_notification.html', context)
        text_content = strip_tags(html_content)

        subject = f'New Order Allocated - #{order.order_number}'

        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[store.email],
        )
        email.attach_alternative(html_content, 'text/html')
        email.send()

        logger.info('Store notification email sent for %s to %s', order.order_number, store.email)
    except Exception as e:
        logger.error('Failed to send store notification email for %s: %s', order.order_number, str(e), exc_info=True)


# ── Return / reverse pickup notifications ──────────────────────────────────

RETURN_EMAIL_SUBJECTS = {
    'return_requested': 'Return Request Received - Order #{order_number}',
    'partner_selected': 'Delivery Partner Selected - Return {return_id}',
    'payment_pending': 'Complete Return Shipping Payment - Return {return_id}',
    'payment_confirmed': 'Return Shipping Payment Confirmed - Return {return_id}',
    'pickup_booked': 'Reverse Pickup Booked - Return {return_id}',
    'pickup_confirmed': 'Pickup Confirmed - Return {return_id}',
    'product_picked_up': 'Your Return Has Been Picked Up - Return {return_id}',
    'in_transit': 'Returned Product In Transit - Return {return_id}',
    'delivered_to_warehouse': 'Return Delivered to Warehouse - Return {return_id}',
    'quality_check': 'Quality Check Result - Return {return_id}',
    'refund_initiated': 'Refund Initiated - Return {return_id}',
    'return_rejected': 'Return Request Rejected - Return {return_id}',
    'return_completed': 'Return Completed - Return {return_id}',
}


def send_return_email(return_request, stage, extra_context=None):
    """Send a return-status email. Failures never break the return workflow."""
    try:
        subject_template = RETURN_EMAIL_SUBJECTS.get(stage)
        if not subject_template:
            logger.warning('No email template configured for return stage %s', stage)
            return False
        context = {
            'return_request': return_request,
            'order': return_request.order,
            'stage': stage,
            'stage_label': subject_template.format(
                order_number=return_request.order.order_number,
                return_id=return_request.return_id,
            ),
            'customer_name': (
                return_request.order.user.get_full_name()
                or return_request.order.customer_name
                or return_request.order.user.email
            ),
            # Only the final customer-facing charge is exposed by email.
            'customer_charge': return_request.customer_charge,
            'partner_name': return_request.selected_provider_name,
            'awb': return_request.reverse_awb,
            'tracking_url': return_request.tracking_url,
        }
        if extra_context:
            context.update(extra_context)
        html_content = render_to_string('store/email/return_status_email.html', context)
        email = EmailMultiAlternatives(
            subject=subject_template.format(
                order_number=return_request.order.order_number,
                return_id=return_request.return_id,
            ),
            body=strip_tags(html_content),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[return_request.order.user.email],
        )
        email.attach_alternative(html_content, 'text/html')
        email.send()
        logger.info(
            'Return email (%s) sent for %s to %s',
            stage, return_request.return_id, return_request.order.user.email,
        )
        return True
    except Exception as exc:
        logger.error(
            'Failed to send return email (%s) for %s: %s',
            stage, return_request.return_id, exc, exc_info=True,
        )
        return False


def send_admin_notification(order):
    try:
        admin_email = getattr(settings, 'ADMIN_EMAIL', None)
        if not admin_email:
            logger.warning('ADMIN_EMAIL not set, skipping admin notification for %s', order.order_number)
            return

        context = _build_email_context(order)
        html_content = render_to_string('store/email/email_invoice.html', context)
        text_content = strip_tags(html_content)

        subject = f'New Order Received - #{order.order_number}'

        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[admin_email],
        )
        email.attach_alternative(html_content, 'text/html')
        email.send()

        logger.info('Admin notification sent for %s to %s', order.order_number, admin_email)
    except Exception as e:
        logger.error('Failed to send admin notification for %s: %s', order.order_number, str(e), exc_info=True)

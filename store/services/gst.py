"""GST-inclusive pricing, invoice, credit-note, and reporting services."""
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from store.models import (
    GSTCreditNote,
    GSTCreditNoteLine,
    GSTHSNRate,
    GSTInvoice,
    GSTInvoiceLine,
    InvoiceSequence,
    Order,
    SellerGSTRegistration,
    Store,
)

CENT = Decimal('0.01')
HUNDRED = Decimal('100')
ZERO = Decimal('0.00')

STATE_CODES = {
    'andaman and nicobar islands': '35',
    'andhra pradesh': '37',
    'arunachal pradesh': '12',
    'assam': '18',
    'bihar': '10',
    'chandigarh': '04',
    'chhattisgarh': '22',
    'dadra and nagar haveli and daman and diu': '26',
    'delhi': '07',
    'goa': '30',
    'gujarat': '24',
    'haryana': '06',
    'himachal pradesh': '02',
    'jammu and kashmir': '01',
    'jammu & kashmir': '01',
    'jharkhand': '20',
    'karnataka': '29',
    'kerala': '32',
    'ladakh': '38',
    'lakshadweep': '31',
    'madhya pradesh': '23',
    'maharashtra': '27',
    'manipur': '14',
    'meghalaya': '17',
    'mizoram': '15',
    'nagaland': '13',
    'odisha': '21',
    'orissa': '21',
    'puducherry': '34',
    'pondicherry': '34',
    'punjab': '03',
    'rajasthan': '08',
    'sikkim': '11',
    'tamil nadu': '33',
    'telangana': '36',
    'tripura': '16',
    'uttar pradesh': '09',
    'uttarakhand': '05',
    'uttaranchal': '05',
    'west bengal': '19',
}

class GSTConfigurationError(ValueError):
    """Raised when a transaction cannot be safely taxed from configured data."""


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def state_code_for_name(state):
    key = ' '.join((state or '').strip().casefold().replace('&', 'and').split())
    code = STATE_CODES.get(key)
    if not code:
        raise GSTConfigurationError(
            f'GST state code is not configured for place of supply "{state}".'
        )
    return code


def resolve_seller_registration(store=None):
    if store is not None:
        return SellerGSTRegistration.objects.filter(
            store=store,
            is_active=True,
        ).first()
    return SellerGSTRegistration.objects.filter(
        store__isnull=True,
        is_default=True,
        is_active=True,
    ).first()


def resolve_hsn_tax_rate(hsn_code, description, as_of=None):
    as_of = as_of or timezone.localdate()
    hsn_code = (hsn_code or '').strip()
    if not hsn_code:
        raise GSTConfigurationError(
            f'HSN code is missing for {description}.'
        )
    if not hsn_code.isdigit() or len(hsn_code) not in (4, 6, 8):
        raise GSTConfigurationError(
            f'HSN code "{hsn_code}" for {description} must be 4, 6, or 8 digits.'
        )
    # HSN codes are hierarchical: an 8-digit product code can inherit the
    # rate configured for its 6- or 4-digit parent when no exact rate exists.
    candidate_codes = []
    for length in (len(hsn_code), 6, 4):
        prefix = hsn_code[:length]
        if len(prefix) in (4, 6, 8) and prefix not in candidate_codes:
            candidate_codes.append(prefix)

    rate = None
    for candidate_code in candidate_codes:
        rate = GSTHSNRate.objects.filter(
            hsn_code=candidate_code,
            is_active=True,
            effective_from__lte=as_of,
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=as_of)
        ).order_by('-effective_from').first()
        if rate:
            break

    if not rate:
        raise GSTConfigurationError(
            f'No active GST rate is configured for HSN {hsn_code} on {as_of}.'
        )
    return hsn_code, rate.gst_rate


def resolve_tax_rate(order_item, as_of=None):
    variant_hsn = (getattr(order_item.variant, 'hsn_code', '') or '').strip()
    hsn_code = variant_hsn or (order_item.product.hsn_code or '').strip()
    return resolve_hsn_tax_rate(hsn_code, order_item.product.name, as_of)


def calculate_inclusive_tax(gross_amount, gst_rate, interstate):
    gross_amount = money(gross_amount)
    gst_rate = Decimal(gst_rate)
    if gross_amount < ZERO or gst_rate < ZERO:
        raise ValueError('Price and GST rate must not be negative.')
    if gst_rate == ZERO:
        taxable = gross_amount
        total_gst = ZERO
    else:
        taxable = money(gross_amount * HUNDRED / (HUNDRED + gst_rate))
        total_gst = money(gross_amount - taxable)
    if interstate:
        cgst = ZERO
        sgst = ZERO
        igst = total_gst
    else:
        cgst = money(total_gst / 2)
        sgst = money(total_gst - cgst)
        igst = ZERO
    return {
        'taxable_value': taxable,
        'cgst_amount': cgst,
        'sgst_amount': sgst,
        'igst_amount': igst,
        'tax_amount': total_gst,
        'gross_amount': gross_amount,
    }


def _financial_year(day):
    start_year = day.year if day.month >= 4 else day.year - 1
    return f'{start_year % 100:02d}-{(start_year + 1) % 100:02d}'


def _next_document_number(registration, document_type, issue_date):
    # Lock the registration row first so creating a sequence for a new year
    # cannot race another invoice request for the same GSTIN.
    SellerGSTRegistration.objects.select_for_update().get(pk=registration.pk)
    sequence, _ = InvoiceSequence.objects.get_or_create(
        seller_registration=registration,
        financial_year=_financial_year(issue_date),
        document_type=document_type,
    )
    sequence = InvoiceSequence.objects.select_for_update().get(pk=sequence.pk)
    sequence.last_number += 1
    sequence.save(update_fields=['last_number'])
    prefix = 'INV' if document_type == 'INV' else 'CN'
    return f'{prefix}/{sequence.financial_year}/{sequence.last_number:06d}'


def _format_shipping_address(order):
    return ', '.join(
        part for part in (
            order.shipping_address,
            order.shipping_city,
            order.shipping_state,
            order.shipping_zipcode,
            order.shipping_country,
        ) if part
    )


@transaction.atomic
def snapshot_order_tax(order, registration=None, as_of=None):
    order = Order.objects.select_for_update().get(pk=order.pk)
    registration = registration or order.seller_registration
    if registration is None or not registration.is_active:
        raise GSTConfigurationError('An active seller GST registration is required.')
    place_state = order.billing_state.strip() or order.shipping_state
    place_code = state_code_for_name(place_state)
    if order.billing_state and order.customer_gstin:
        if order.customer_gstin[:2] != place_code:
            raise GSTConfigurationError(
                'Billing state must match the state code in the customer GSTIN.'
            )
    interstate = registration.state_code != place_code
    as_of = as_of or timezone.localdate()
    for item in order.items.select_related('product', 'variant').order_by('pk'):
        hsn_code, gst_rate = resolve_tax_rate(item, as_of)
        gross = money(item.price * item.quantity)
        mrp_total = money((item.mrp or item.price) * item.quantity)
        amounts = calculate_inclusive_tax(gross, gst_rate, interstate)
        item.hsn_code = hsn_code
        item.gst_rate = gst_rate
        item.discount_amount = money(max(mrp_total - gross, ZERO))
        item.taxable_value = amounts['taxable_value']
        item.cgst_amount = amounts['cgst_amount']
        item.sgst_amount = amounts['sgst_amount']
        item.igst_amount = amounts['igst_amount']
        item.tax_amount = amounts['tax_amount']
        item.save(update_fields=[
            'hsn_code', 'gst_rate', 'discount_amount', 'taxable_value',
            'cgst_amount', 'sgst_amount', 'igst_amount', 'tax_amount',
        ])
    shipping_charge = money(order.shipping_charge)
    shipping_snapshot = {
        'shipping_hsn_code': '',
        'shipping_gst_rate': ZERO,
        'shipping_taxable_value': ZERO,
        'shipping_cgst_amount': ZERO,
        'shipping_sgst_amount': ZERO,
        'shipping_igst_amount': ZERO,
        'shipping_tax_amount': ZERO,
    }
    if shipping_charge:
        shipping_hsn_code, shipping_gst_rate = resolve_hsn_tax_rate(
            registration.shipping_hsn_code,
            'shipping charges',
            as_of,
        )
        shipping_tax = calculate_inclusive_tax(
            shipping_charge,
            shipping_gst_rate,
            interstate,
        )
        shipping_snapshot = {
            'shipping_hsn_code': shipping_hsn_code,
            'shipping_gst_rate': shipping_gst_rate,
            'shipping_taxable_value': shipping_tax['taxable_value'],
            'shipping_cgst_amount': shipping_tax['cgst_amount'],
            'shipping_sgst_amount': shipping_tax['sgst_amount'],
            'shipping_igst_amount': shipping_tax['igst_amount'],
            'shipping_tax_amount': shipping_tax['tax_amount'],
        }
    order.seller_registration = registration
    order.place_of_supply_state = place_state
    order.place_of_supply_state_code = place_code
    for field, value in shipping_snapshot.items():
        setattr(order, field, value)
    order.save(update_fields=[
        'seller_registration',
        'place_of_supply_state',
        'place_of_supply_state_code',
        *shipping_snapshot.keys(),
    ])
    return order


@transaction.atomic
def generate_invoice_for_order(order, issue_date=None):
    order = Order.objects.select_for_update().select_related(
        'seller_registration', 'assigned_store', 'user'
    ).get(pk=order.pk)
    existing = GSTInvoice.objects.filter(order=order).first()
    if existing:
        return existing
    if order.payment_status != 'completed' and order.payment_method != 'cod':
        raise GSTConfigurationError('Invoice can only be generated for a confirmed payment or COD order.')

    registration = order.seller_registration or resolve_seller_registration(order.assigned_store)
    if registration is None or not registration.is_active:
        raise GSTConfigurationError('No active seller GST registration is configured for this order.')
    if not order.place_of_supply_state_code:
        order.place_of_supply_state_code = state_code_for_name(order.shipping_state)
    expected_place_code = state_code_for_name(
        order.billing_state.strip() or order.shipping_state
    )
    if (
        not all(item.hsn_code and item.gst_rate is not None for item in order.items.all())
        or (order.shipping_charge and not order.shipping_hsn_code)
        or order.place_of_supply_state_code != expected_place_code
    ):
        order = snapshot_order_tax(order, registration, issue_date or timezone.localdate())

    items = list(order.items.select_related('product', 'product__brand_ref').order_by('pk'))
    total_mrp = money(sum(
        ((item.mrp or item.price) * item.quantity for item in items),
        ZERO,
    ))
    total_discount = money(sum((item.discount_amount for item in items), ZERO))
    taxable = money(sum((item.taxable_value for item in items), ZERO) + order.shipping_taxable_value)
    cgst = money(sum((item.cgst_amount for item in items), ZERO) + order.shipping_cgst_amount)
    sgst = money(sum((item.sgst_amount for item in items), ZERO) + order.shipping_sgst_amount)
    igst = money(sum((item.igst_amount for item in items), ZERO) + order.shipping_igst_amount)
    total_gst = money(cgst + sgst + igst)
    shipping_charge = money(order.shipping_charge)
    payable = money(sum((item.price * item.quantity for item in items), ZERO) + shipping_charge)
    if payable != money(order.total_amount):
        raise ValidationError(
            f'Invoice total {payable} does not match order total {money(order.total_amount)}.'
        )
    issue_date = issue_date or timezone.localdate()
    invoice = GSTInvoice.objects.create(
        invoice_number=_next_document_number(registration, 'INV', issue_date),
        order=order,
        seller_registration=registration,
        invoice_date=issue_date,
        seller_legal_name=registration.legal_name,
        seller_gstin=registration.gstin,
        seller_address=registration.address,
        seller_state=registration.state,
        seller_state_code=registration.state_code,
        customer_name=order.customer_name or order.user.get_full_name() or order.user.username,
        customer_gstin=order.customer_gstin,
        billing_address=order.billing_address or _format_shipping_address(order),
        billing_state=order.billing_state,
        shipping_address=_format_shipping_address(order),
        place_of_supply_state=order.place_of_supply_state or order.shipping_state,
        place_of_supply_state_code=order.place_of_supply_state_code,
        total_mrp=total_mrp,
        total_discount=total_discount,
        taxable_amount=taxable,
        cgst_amount=cgst,
        sgst_amount=sgst,
        igst_amount=igst,
        shipping_charge=shipping_charge,
        shipping_hsn_code=order.shipping_hsn_code,
        shipping_gst_rate=order.shipping_gst_rate,
        shipping_taxable_value=order.shipping_taxable_value,
        shipping_cgst_amount=order.shipping_cgst_amount,
        shipping_sgst_amount=order.shipping_sgst_amount,
        shipping_igst_amount=order.shipping_igst_amount,
        shipping_tax=order.shipping_tax_amount,
        total_gst=total_gst,
        total_amount=payable,
        amount_paid=payable if order.payment_status == 'completed' else ZERO,
        balance_due=ZERO if order.payment_status == 'completed' else payable,
    )
    GSTInvoiceLine.objects.bulk_create([
        GSTInvoiceLine(
            invoice=invoice,
            order_item=item,
            brand=item.product.brand_ref.name if item.product.brand_ref else item.product.brand,
            product_name=item.product.name,
            sku=item.sku,
            hsn_code=item.hsn_code,
            quantity=item.quantity,
            mrp=money(item.mrp or item.price),
            discount_amount=item.discount_amount,
            selling_price=money(item.price),
            taxable_value=item.taxable_value,
            gst_rate=item.gst_rate,
            cgst_amount=item.cgst_amount,
            sgst_amount=item.sgst_amount,
            igst_amount=item.igst_amount,
            line_total=money(item.price * item.quantity),
        )
        for item in items
    ])
    return invoice


@transaction.atomic
def create_credit_note(invoice, return_quantities, reason, issue_date=None):
    invoice = GSTInvoice.objects.select_for_update().get(pk=invoice.pk)
    if not reason.strip():
        raise ValueError('A credit note reason is required.')
    issue_date = issue_date or timezone.localdate()
    requested = {int(item_id): int(qty) for item_id, qty in return_quantities.items()}
    if not requested or any(qty <= 0 for qty in requested.values()):
        raise ValueError('Return quantities must be positive.')

    selected_lines = list(
        invoice.lines.select_for_update().filter(order_item_id__in=requested).order_by('pk')
    )
    if len(selected_lines) != len(requested):
        raise ValueError('A requested order item is not part of this invoice.')

    note = GSTCreditNote.objects.create(
        credit_note_number=_next_document_number(
            invoice.seller_registration, 'CN', issue_date
        ),
        invoice=invoice,
        reason=reason.strip(),
        issue_date=issue_date,
        taxable_amount=ZERO,
        cgst_amount=ZERO,
        sgst_amount=ZERO,
        igst_amount=ZERO,
        total_gst=ZERO,
        total_amount=ZERO,
    )
    note_lines = []
    for line in selected_lines:
        quantity = requested[line.order_item_id]
        previous = line.credit_note_lines.aggregate(
            quantity=Sum('quantity'),
            taxable=Sum('taxable_value'),
            cgst=Sum('cgst_amount'),
            sgst=Sum('sgst_amount'),
            igst=Sum('igst_amount'),
            total=Sum('total_amount'),
        )
        previously_returned = previous['quantity'] or 0
        if previously_returned + quantity > line.quantity:
            raise ValueError(f'Return quantity exceeds invoiced quantity for {line.sku}.')

        def prorate(amount, already_credited):
            if previously_returned + quantity == line.quantity:
                return money(amount - (already_credited or ZERO))
            cumulative = money(amount * (previously_returned + quantity) / line.quantity)
            return money(cumulative - (already_credited or ZERO))

        taxable = prorate(line.taxable_value, previous['taxable'])
        cgst = prorate(line.cgst_amount, previous['cgst'])
        sgst = prorate(line.sgst_amount, previous['sgst'])
        igst = prorate(line.igst_amount, previous['igst'])
        line_total = prorate(line.line_total, previous['total'])
        note_lines.append(GSTCreditNoteLine(
            credit_note=note,
            invoice_line=line,
            quantity=quantity,
            taxable_value=taxable,
            cgst_amount=cgst,
            sgst_amount=sgst,
            igst_amount=igst,
            total_gst=money(cgst + sgst + igst),
            total_amount=line_total,
        ))
    GSTCreditNoteLine.objects.bulk_create(note_lines)
    note.taxable_amount = money(sum((row.taxable_value for row in note_lines), ZERO))
    note.cgst_amount = money(sum((row.cgst_amount for row in note_lines), ZERO))
    note.sgst_amount = money(sum((row.sgst_amount for row in note_lines), ZERO))
    note.igst_amount = money(sum((row.igst_amount for row in note_lines), ZERO))
    note.total_gst = money(note.cgst_amount + note.sgst_amount + note.igst_amount)
    note.total_amount = money(sum((row.total_amount for row in note_lines), ZERO))
    note.save(update_fields=[
        'taxable_amount', 'cgst_amount', 'sgst_amount', 'igst_amount',
        'total_gst', 'total_amount',
    ])
    return note


def gst_summary_report(start_date=None, end_date=None):
    rows = GSTInvoiceLine.objects.select_related(
        'invoice', 'invoice__order', 'order_item__product', 'order_item__product__brand_ref'
    ).prefetch_related('credit_note_lines')
    if start_date:
        rows = rows.filter(invoice__invoice_date__gte=start_date)
    if end_date:
        rows = rows.filter(invoice__invoice_date__lte=end_date)
    grouped = defaultdict(lambda: {
        'quantity': 0,
        'taxable_value': ZERO,
        'cgst_amount': ZERO,
        'sgst_amount': ZERO,
        'igst_amount': ZERO,
        'total_gst': ZERO,
    })
    for line in rows:
        credited_lines = list(line.credit_note_lines.all())
        credited_quantity = sum(note_line.quantity for note_line in credited_lines)
        credited_taxable = sum((note_line.taxable_value for note_line in credited_lines), ZERO)
        credited_cgst = sum((note_line.cgst_amount for note_line in credited_lines), ZERO)
        credited_sgst = sum((note_line.sgst_amount for note_line in credited_lines), ZERO)
        credited_igst = sum((note_line.igst_amount for note_line in credited_lines), ZERO)
        brand = line.brand
        key = (
            line.hsn_code,
            line.gst_rate,
            brand,
            line.invoice.place_of_supply_state,
            line.invoice.place_of_supply_state_code,
        )
        summary = grouped[key]
        summary['quantity'] += line.quantity - credited_quantity
        summary['taxable_value'] += line.taxable_value - credited_taxable
        summary['cgst_amount'] += line.cgst_amount - credited_cgst
        summary['sgst_amount'] += line.sgst_amount - credited_sgst
        summary['igst_amount'] += line.igst_amount - credited_igst
        summary['total_gst'] += (
            line.cgst_amount + line.sgst_amount + line.igst_amount
            - credited_cgst - credited_sgst - credited_igst
        )
    return [
        {
            'hsn_code': key[0],
            'gst_rate': key[1],
            'brand': key[2],
            'state': key[3],
            'state_code': key[4],
            **{
                field: money(value) if field != 'quantity' else value
                for field, value in values.items()
            },
        }
        for key, values in sorted(grouped.items(), key=lambda row: row[0])
    ]

"""Store-wise inventory helpers.

Every stock movement goes through this module so that numbers stay consistent,
negative stock is prevented, and the website's ``ProductVariant.stock`` stays
in sync with store and branch inventory.
"""
import logging

from django.db import transaction
from django.db.models import Sum

from .models import BranchStock, ProductVariant, StoreInventory

logger = logging.getLogger(__name__)


def resolve_variant(product, variant=None):
    """Return the given variant or the first active variant for the product."""
    if variant is not None:
        return variant
    return product.variants.filter(is_active=True).order_by('id').first()


def get_or_create_inventory(store, product, variant=None):
    """Return the StoreInventory row for (store, sku), creating it if needed."""
    variant = resolve_variant(product, variant)
    sku = (variant.sku if variant else product.sku) or f'{product.id:08d}'
    inv, _ = StoreInventory.objects.get_or_create(
        store=store,
        variant=variant,
        defaults={
            'sku': sku,
            'quantity': 0,
        },
    )
    return inv


def sync_variant_stock(variant):
    """Mirror store stock to the website's ProductVariant.stock."""
    if not variant:
        return
    sync_variant_stocks([variant.pk])


def sync_variant_stocks(variant_ids):
    """Mirror mapped store and branch stock to website variant totals."""
    variant_ids = set(variant_ids)
    if not variant_ids:
        return
    store_totals = dict(
        StoreInventory.objects.filter(
            variant_id__in=variant_ids,
            store__is_active=True,
        ).values('variant_id').annotate(total=Sum('quantity')).values_list(
            'variant_id', 'total'
        )
    )
    branch_totals = dict(
        BranchStock.objects.filter(
            variant_id__in=variant_ids,
            branch__store__is_active=True,
        ).values('variant_id').annotate(total=Sum('stock')).values_list(
            'variant_id', 'total'
        )
    )
    variants = list(ProductVariant.objects.filter(pk__in=variant_ids))
    for variant in variants:
        variant.stock = (
            (store_totals.get(variant.pk) or 0)
            + (branch_totals.get(variant.pk) or 0)
        )
    ProductVariant.objects.bulk_update(variants, ['stock'])


@transaction.atomic
def issue_branch_stock(branch_stock, quantity, product, variant, store,
                       reference_id='', user=None):
    """Issue mapped branch stock as part of a store allocation."""
    if quantity <= 0:
        raise ValueError('Quantity must be positive.')
    row = BranchStock.objects.select_for_update().select_related('branch').get(
        pk=branch_stock.pk
    )
    if row.stock < quantity:
        raise ValueError(
            f'Insufficient branch stock: {row.branch.name} has {row.stock}, '
            f'requested {quantity}.'
        )
    row.stock -= quantity
    row.save(update_fields=['stock', 'updated_at'])
    return row


def current_stock(store, product, variant=None):
    inv = get_or_create_inventory(store, product, variant)
    branch_quantity = BranchStock.objects.filter(
        branch__store=store,
        variant_id=inv.variant_id,
    ).aggregate(total=Sum('stock'))['total'] or 0
    return inv.quantity + branch_quantity


@transaction.atomic
def receive_stock(store, product, quantity, variant=None, stock_type='grn',
                  reference_type='', reference_id='', note='', user=None):
    """Add stock to a store (GRN / transfer in / return)."""
    if quantity <= 0:
        raise ValueError('Quantity must be positive.')
    inv = get_or_create_inventory(store, product, variant)
    inv = StoreInventory.objects.select_for_update().get(pk=inv.pk)
    inv.quantity += quantity
    inv.save(update_fields=['quantity', 'updated_at'])
    return inv


@transaction.atomic
def issue_stock(store, product, quantity, variant=None, stock_type='sale',
                reference_type='', reference_id='', note='', user=None, allow_negative=False,
                require_available=False):
    """Remove stock from a store (sale / transfer out / damage)."""
    if quantity <= 0:
        raise ValueError('Quantity must be positive.')
    inv = get_or_create_inventory(store, product, variant)
    inv = StoreInventory.objects.select_for_update().get(pk=inv.pk)
    available = inv.quantity - inv.reserved - inv.damaged - inv.in_transit
    if not allow_negative and (
        inv.quantity < quantity or (require_available and available < quantity)
    ):
        stock_count = max(available, 0) if require_available else inv.quantity
        raise ValueError(
            f'Insufficient stock: {inv.sku} has {stock_count}, requested {quantity}.'
        )
    inv.quantity -= quantity
    inv.save(update_fields=['quantity', 'updated_at'])
    return inv


@transaction.atomic
def adjust_stock(store, product, new_quantity, variant=None, reason='physical_count',
                 note='', user=None):
    """Set stock to an exact value (physical count / adjustment)."""
    inv = get_or_create_inventory(store, product, variant)
    inv = StoreInventory.objects.select_for_update().get(pk=inv.pk)
    inv.quantity = max(0, new_quantity)
    inv.save(update_fields=['quantity', 'updated_at'])
    return inv


@transaction.atomic
def transfer_stock(source, destination, product, quantity, variant=None,
                   source_kind='store', destination_kind='store', reference='', user=None):
    """Move stock between stores."""
    if quantity <= 0:
        raise ValueError('Quantity must be positive.')
    issue_stock(source, product, quantity, variant, stock_type='transfer_out',
                reference_type='transfer', reference_id=reference, note='Transfer out', user=user)
    receive_stock(destination, product, quantity, variant, stock_type='transfer_in',
                  reference_type='transfer', reference_id=reference, note='Transfer in', user=user)
    return True

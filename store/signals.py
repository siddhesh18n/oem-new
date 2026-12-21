import logging
import re
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver, Signal
from django.contrib.auth.models import User
from django.utils.text import slugify
from .models import (
    Branch, BranchStock, Product, ProductVariant, Brand, Category,
    MainCategory, SubCategory, UserProfile, StoreInventory,
)

logger = logging.getLogger(__name__)

order_confirmed = Signal()


def _sync_store_inventory_variant(sender, instance, **kwargs):
    from .inventory import sync_variant_stock

    sync_variant_stock(ProductVariant(pk=instance.variant_id))


def _sync_branch_stock_variant(sender, instance, **kwargs):
    from .inventory import sync_variant_stock

    mapped_store_id = Branch.objects.filter(
        pk=instance.branch_id
    ).values_list('store_id', flat=True).first()
    if mapped_store_id:
        variant = instance.variant
        StoreInventory.objects.get_or_create(
            store_id=mapped_store_id,
            variant_id=instance.variant_id,
            defaults={
                'sku': variant.sku,
                'color': variant.color,
                'size': variant.size,
                'quantity': 0,
            },
        )
    if mapped_store_id or StoreInventory.objects.filter(
        variant_id=instance.variant_id
    ).exists():
        sync_variant_stock(ProductVariant(pk=instance.variant_id))


def _sync_branch_mapping(sender, instance, **kwargs):
    branch_stocks = list(
        instance.stock_items.select_related('variant__color', 'variant__size').all()
    )
    if not branch_stocks:
        return
    variants = {row.variant_id: row.variant for row in branch_stocks}
    variants_to_sync = set()
    if instance.store_id:
        existing_ids = set(
            StoreInventory.objects.filter(
                store_id=instance.store_id,
                variant_id__in=variants,
            ).values_list('variant_id', flat=True)
        )
        StoreInventory.objects.bulk_create(
            [
                StoreInventory(
                    store_id=instance.store_id,
                    variant_id=variant_id,
                    sku=variant.sku,
                    color=variant.color,
                    size=variant.size,
                    quantity=0,
                )
                for variant_id, variant in variants.items()
                if variant_id not in existing_ids
            ],
            ignore_conflicts=True,
        )
        variants_to_sync.update(variants)
    else:
        variants_to_sync.update(
            StoreInventory.objects.filter(
                variant_id__in=variants,
            ).values_list('variant_id', flat=True)
        )
    from .inventory import sync_variant_stocks

    sync_variant_stocks(variants_to_sync)


post_save.connect(_sync_store_inventory_variant, sender=StoreInventory)
post_delete.connect(_sync_store_inventory_variant, sender=StoreInventory)
post_save.connect(_sync_branch_stock_variant, sender=BranchStock)
post_delete.connect(_sync_branch_stock_variant, sender=BranchStock)
post_save.connect(_sync_branch_mapping, sender=Branch)


@receiver(post_save, sender=Product)
def update_variant_skus(sender, instance, created, **kwargs):
    """Auto-create default variant if product has no variants
       and has legacy flat color/size fields (backward compatibility).
    """
    if kwargs.get('raw'):
        return  # loaddata/fixtures: never auto-create related rows
    if created and not instance.variants.exists():
        if instance.color or instance.size:
            from .models import Color, Size, ProductVariant
            color_obj = None
            size_obj = None
            if instance.color:
                color_obj, _ = Color.objects.get_or_create(name=instance.color)
            if instance.size:
                size_obj, _ = Size.objects.get_or_create(name=instance.size)
            ProductVariant.objects.get_or_create(
                product=instance,
                color=color_obj,
                size=size_obj,
                defaults={
                    'sku': instance.sku or f'{instance.id}-default',
                    'price': instance.price,
                    'mrp': instance.mrp,
                    'stock': instance.stock,
                    'barcode': instance.barcode,
                    'is_active': True,
                }
            )


@receiver(pre_save, sender=Product)
def auto_generate_seo(sender, instance, **kwargs):
    if not instance.meta_title and instance.name:
        instance.meta_title = instance.name
    if not instance.meta_description and instance.description:
        clean_desc = re.sub(r'<[^>]+>', '', instance.description)
        instance.meta_description = clean_desc[:200]
    if not instance.meta_keywords and instance.name:
        words = re.sub(r'[^\w\s]', '', instance.name).split()
        instance.meta_keywords = ', '.join(words[:10])


@receiver(pre_save, sender=Brand)
def auto_generate_brand_seo(sender, instance, **kwargs):
    if not instance.meta_title and instance.name:
        instance.meta_title = instance.name
    if not instance.meta_description and instance.description:
        instance.meta_description = instance.description[:200]


@receiver(pre_save, sender=Category)
def auto_generate_category_slug(sender, instance, **kwargs):
    if not instance.slug:
        from django.utils.text import slugify
        base = slugify(instance.name)
        from .models import generate_unique_slug
        instance.slug = generate_unique_slug(Category, base, 100)


@receiver(pre_save, sender=MainCategory)
def auto_generate_maincategory_seo(sender, instance, **kwargs):
    if not instance.slug:
        instance.slug = slugify(instance.name)
    if not instance.meta_title and instance.name:
        instance.meta_title = instance.name
    if not instance.meta_description and instance.description:
        instance.meta_description = instance.description[:200]


@receiver(pre_save, sender=SubCategory)
def auto_generate_subcategory_seo(sender, instance, **kwargs):
    if not instance.slug:
        from .models import generate_unique_slug
        base = slugify(instance.name)
        instance.slug = generate_unique_slug(SubCategory, base, 100)
    if not instance.meta_title and instance.name:
        instance.meta_title = instance.name
    if not instance.meta_description and instance.description:
        instance.meta_description = instance.description[:200]


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    if kwargs.get('raw'):
        return
    if created:
        UserProfile.objects.get_or_create(user=instance)


@receiver(post_save, sender=User)
def save_user_profile(sender, instance, **kwargs):
    if kwargs.get('raw'):
        return
    if hasattr(instance, 'profile'):
        instance.profile.save()


@receiver(order_confirmed)
def handle_order_confirmed(sender, order, **kwargs):
    from .services.email_service import send_order_confirmation_email, send_admin_notification
    from .allocation import allocate_order_to_store

    # Auto-allocate order to nearest store with stock
    try:
        store, can_fulfill = allocate_order_to_store(order)
        if store:
            logger.info('Order %s auto-allocated to store %s', order.order_number, store.store_id)
        else:
            logger.warning('Order %s: No store found for auto-allocation', order.order_number)
    except Exception as e:
        logger.error('Order %s: Auto-allocation failed: %s', order.order_number, str(e))

    send_order_confirmation_email(order)
    send_admin_notification(order)

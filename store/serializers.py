from django.db.models import Sum
from rest_framework import serializers
from .models import BranchStock, Store, StoreInventory, Order, OrderItem, Shipment, TrackingHistory, Product, ProductVariant


class StoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = Store
        fields = ['id', 'manager_name', 'store_id', 'store_code', 'address', 'city', 'state', 'pincode', 'latitude', 'longitude', 'contact_number', 'phone', 'email', 'is_active']


class StoreInventorySerializer(serializers.ModelSerializer):
    store_name = serializers.CharField(source='store.manager_name', read_only=True)
    store_code = serializers.CharField(source='store.store_code', read_only=True)
    product_name = serializers.SerializerMethodField()
    color_name = serializers.SerializerMethodField()
    size_name = serializers.SerializerMethodField()
    branch_quantity = serializers.SerializerMethodField()
    total_quantity = serializers.SerializerMethodField()

    class Meta:
        model = StoreInventory
        fields = ['id', 'store', 'store_name', 'store_code', 'variant', 'product_name', 'sku', 'color', 'color_name', 'size', 'size_name', 'quantity', 'branch_quantity', 'total_quantity', 'created_at', 'updated_at']

    def get_branch_quantity(self, obj):
        if hasattr(obj, 'branch_quantity'):
            return obj.branch_quantity
        return BranchStock.objects.filter(
            branch__store_id=obj.store_id,
            variant_id=obj.variant_id,
        ).aggregate(total=Sum('stock'))['total'] or 0

    def get_total_quantity(self, obj):
        return obj.quantity + self.get_branch_quantity(obj)

    def get_product_name(self, obj):
        return obj.variant.product.name if obj.variant and obj.variant.product else ''

    def get_color_name(self, obj):
        return obj.color.name if obj.color else (obj.variant.color.name if obj.variant and obj.variant.color else '')

    def get_size_name(self, obj):
        return obj.size.name if obj.size else (obj.variant.size.name if obj.variant and obj.variant.size else '')


class StoreInventoryUpdateSerializer(serializers.Serializer):
    store_id = serializers.IntegerField(required=True)
    variant_id = serializers.IntegerField(required=True)
    quantity = serializers.IntegerField(min_value=0, required=True)


class OrderItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source='product.name', read_only=True)
    product_image = serializers.SerializerMethodField()

    class Meta:
        model = OrderItem
        fields = ['id', 'product', 'product_name', 'product_image', 'variant', 'sku', 'quantity', 'price', 'size', 'color']

    def get_product_image(self, obj):
        return obj.product.primary_image if obj.product else ''


class TrackingHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = TrackingHistory
        fields = ['id', 'status', 'location', 'remarks', 'created_at']


class ShipmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shipment
        fields = ['id', 'shipment_id', 'awb_code', 'courier_name', 'tracking_number', 'status', 'created_at', 'updated_at']


class ShipmentUpdateSerializer(serializers.Serializer):
    awb_code = serializers.CharField(required=False, allow_blank=True)
    courier_name = serializers.CharField(required=False, allow_blank=True)
    tracking_number = serializers.CharField(required=False, allow_blank=True)
    status = serializers.ChoiceField(choices=['pending', 'picked', 'in_transit', 'out_for_delivery', 'delivered', 'failed', 'rto'], required=False)


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    assigned_store_name = serializers.SerializerMethodField()
    assigned_store_city = serializers.SerializerMethodField()
    tracking_history = TrackingHistorySerializer(many=True, read_only=True)
    shipments = ShipmentSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = [
            'id', 'order_number', 'user', 'total_amount', 'status', 'payment_status', 'is_backorder',
            'customer_name', 'customer_mobile',
            'shipping_address', 'shipping_city', 'shipping_state', 'shipping_zipcode', 'shipping_country',
            'assigned_store', 'assigned_store_name', 'assigned_store_city',
            'allocated_at',
            'shiprocket_order_id', 'awb_code', 'courier_name', 'tracking_number', 'tracking_url',
            'shipping_status', 'label_url', 'invoice_url',
            'items', 'tracking_history', 'shipments',
            'created_at', 'updated_at',
        ]

    def get_assigned_store_name(self, obj):
        return obj.assigned_store.manager_name if obj.assigned_store else None

    def get_assigned_store_city(self, obj):
        return obj.assigned_store.city if obj.assigned_store else None


class OrderAllocateSerializer(serializers.Serializer):
    order_id = serializers.IntegerField(required=True)
    store_id = serializers.IntegerField(required=False, allow_null=True)

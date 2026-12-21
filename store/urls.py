from django.urls import path, include
from django.views.generic.base import RedirectView
from . import views
from . import admin_views
from . import admin_dashboard_views as adm
from . import store_dashboard_views as store_dash
from . import api
from . import api_views
from . import rbac_dashboard_views as rbac
from . import return_views
from . import return_admin_views
from . import api_key_views
from . import api_key_api
from . import integration_views
from . import integration_api

# ── REST API URLs ─────────────────────────────────────────────────────
api_urls = [
    # Store Inventory
    path('stores/', api.api_store_list, name='api_store_list'),
    path('inventory/', api.api_store_inventory, name='api_store_inventory'),
    path('inventory/<int:store_id>/', api.api_store_inventory, name='api_store_inventory_by_store'),
    path('inventory/update/', api.api_update_store_inventory, name='api_update_inventory'),
    path('inventory/low-stock/', api.api_low_stock_alerts, name='api_low_stock'),
    # Order Allocation
    path('allocate/', api.api_allocate_order, name='api_allocate_order'),
    # Order Tracking
    path('track/<str:order_number>/', api.api_track_order, name='api_track_order'),
    path('my-orders/', api.api_user_orders, name='api_user_orders'),
    # Shipment
    path('shipment/create/<int:order_id>/', api.api_create_shipment, name='api_create_shipment'),
    path('shipment/update/<int:shipment_id>/', api.api_update_shipment, name='api_update_shipment'),
    # Reports
    path('reports/', api.api_dashboard_reports, name='api_reports'),
    # Admin API key management (staff-only, enforced in the views)
    path('admin/api-keys/', api_key_api.api_admin_api_keys, name='api_admin_api_keys'),
    path('admin/api-keys/env/', api_key_api.api_admin_api_key_env, name='api_admin_api_key_env'),
    path('admin/api-keys/import-env/', api_key_api.api_admin_api_key_import_env, name='api_admin_api_key_import_env'),
    path('admin/api-keys/<int:pk>/', api_key_api.api_admin_api_key_detail, name='api_admin_api_key_detail'),
    path('admin/api-keys/<int:pk>/status/', api_key_api.api_admin_api_key_status, name='api_admin_api_key_status'),
    path('admin/api-keys/<int:pk>/test/', api_key_api.api_admin_api_key_test, name='api_admin_api_key_test'),
    path('admin/api-keys/<int:pk>/reveal/', api_key_api.api_admin_api_key_reveal, name='api_admin_api_key_reveal'),
    path('admin/api-keys/<int:pk>/audit/', api_key_api.api_admin_api_key_audit, name='api_admin_api_key_audit'),
    # Integrations Management (also mounted at the exact /api/admin/... paths below)
    path('admin/integrations/', integration_api.api_integrations, name='api_admin_integrations_v1'),
    path('admin/integrations/env/', integration_api.api_integrations_env, name='api_admin_integrations_env_v1'),
    path('admin/integrations/import-env/', integration_api.api_integrations_import_env, name='api_admin_integrations_import_env_v1'),
    path('admin/integrations/<int:pk>/', integration_api.api_integration_detail, name='api_admin_integration_detail_v1'),
    path('admin/integrations/<int:pk>/credentials/', integration_api.api_integration_credentials, name='api_admin_integration_credentials_v1'),
    path('admin/integrations/<int:pk>/credentials/reveal/', integration_api.api_integration_credentials_reveal, name='api_admin_integration_credentials_reveal_v1'),
    path('admin/integrations/<int:pk>/status/', integration_api.api_integration_status, name='api_admin_integration_status_v1'),
    path('admin/integrations/<int:pk>/test-connection/', integration_api.api_integration_test, name='api_admin_integration_test_v1'),
    path('admin/integrations/<int:pk>/logs/', integration_api.api_integration_logs, name='api_admin_integration_logs_v1'),
]

# ── Integrations API (exact /api/admin/integrations/ paths) ──────────
integration_api_urls = [
    path('', integration_api.api_integrations, name='api_admin_integrations'),
    path('env/', integration_api.api_integrations_env, name='api_admin_integrations_env'),
    path('import-env/', integration_api.api_integrations_import_env, name='api_admin_integrations_import_env'),
    path('<int:pk>/', integration_api.api_integration_detail, name='api_admin_integration_detail'),
    path('<int:pk>/credentials/', integration_api.api_integration_credentials, name='api_admin_integration_credentials'),
    path('<int:pk>/credentials/reveal/', integration_api.api_integration_credentials_reveal, name='api_admin_integration_credentials_reveal'),
    path('<int:pk>/status/', integration_api.api_integration_status, name='api_admin_integration_status'),
    path('<int:pk>/test-connection/', integration_api.api_integration_test, name='api_admin_integration_test'),
    path('<int:pk>/logs/', integration_api.api_integration_logs, name='api_admin_integration_logs'),
]

# ── New Admin Dashboard URLs (clean /dashboard/ prefix) ──────────────
dashboard_urls = [
    path('', adm.dashboard, name='adm_dashboard'),
    path('products/', adm.product_list, name='adm_product_list'),
    path('products/add/', adm.product_form, name='adm_product_form'),
    path('products/<int:product_id>/edit/', adm.product_form, name='adm_product_edit'),
    path('products/bulk-delete/', adm.product_bulk_delete, name='adm_product_bulk_delete'),
    path('products/<int:product_id>/<slug:action>/', adm.product_action, name='adm_product_action'),
    path('categories/', adm.category_list, name='adm_category_list'),
    path('categories/create/', adm.category_create, name='adm_category_create'),
    path('categories/<int:cat_id>/<slug:cat_type>/edit/', adm.category_edit, name='adm_category_edit'),
    path('brands/', adm.brand_list, name='adm_brand_list'),
    path('brands/create/', adm.brand_create, name='adm_brand_create'),
    path('variants/', adm.variant_list, name='adm_variant_list'),
    path('colors/', adm.color_list, name='adm_color_list'),
    path('colors/create/', adm.color_create, name='adm_color_create'),
    path('sizes/', adm.size_list, name='adm_size_list'),
    path('sizes/create/', adm.size_create, name='adm_size_create'),
    path('inventory/', adm.inventory, name='adm_inventory'),
    path('inventory/download/', adm.download_inventory_excel, name='adm_inventory_download'),

    path('stock/update/', adm.stock_update, name='adm_stock_update'),
    path('barcode-search/', adm.barcode_search, name='adm_barcode_search'),
    path('import/', adm.import_products, name='adm_import_products'),
    path('import/logs/', adm.import_logs, name='adm_import_logs'),
    path('import/logs/<int:log_id>/errors/', adm.download_error_report, name='adm_download_errors'),
    path('import/branch-stock/', adm.import_branch_stock, name='adm_import_branch_stock'),
    path('import/branch-stock/sample/', adm.download_branch_stock_sample, name='adm_download_branch_stock_sample'),
    path('download-sample/', adm.download_sample, name='adm_download_sample'),
    path('orders/', adm.order_list, name='adm_order_list'),
    path('orders/<slug:status>/', adm.order_list, name='adm_order_status'),
    path('orders/<int:order_id>/detail/', adm.order_detail, name='adm_order_detail'),
    path('orders/<int:order_id>/create-shipment/', adm.create_shiprocket_shipment, name='adm_create_shipment'),
    path('orders/<int:order_id>/retry-shipment/', adm.retry_shiprocket_shipment, name='adm_retry_shiprocket_shipment'),
    path('orders/<int:order_id>/cancel-reallocate/', adm.cancel_and_reallocate_shipment, name='adm_cancel_reallocate_shipment'),
    path('orders/<int:order_id>/sync-tracking/', adm.sync_shiprocket_tracking, name='adm_sync_tracking'),
    path('orders/<int:order_id>/courier-serviceability/', adm.check_courier_serviceability, name='adm_courier_serviceability'),
    path('orders/<int:order_id>/generate-pickup/', adm.generate_pickup_view, name='adm_generate_pickup'),
    path('orders/<int:order_id>/generate-manifest/', adm.generate_manifest_view, name='adm_generate_manifest'),
    path('orders/<int:order_id>/generate-label/', adm.generate_label_view, name='adm_generate_label'),
    path('orders/<int:order_id>/generate-invoice/', adm.generate_invoice_view, name='adm_generate_invoice'),
    path('test-shiprocket/', adm.test_shiprocket_connection, name='adm_test_shiprocket'),
    path('customers/', adm.customer_list, name='adm_customer_list'),
    # Abandoned Carts
    path('abandoned-carts/', adm.abandoned_carts, name='adm_abandoned_carts'),
    path('abandoned-carts/refresh/', adm.abandoned_carts_refresh, name='adm_abandoned_carts_refresh'),
    path('abandoned-carts/<int:cart_id>/', adm.abandoned_cart_detail, name='adm_abandoned_cart_detail'),
    # Stores
    path('stores/', adm.store_list, name='adm_store_list'),
    path('stores/create/', adm.store_create, name='adm_store_create'),
    path('stores/<int:store_id>/edit/', adm.store_edit, name='adm_store_edit'),
    path('stores/<int:store_id>/inventory/', adm.store_inventory_view, name='adm_store_inventory'),
    # Orders
    path('orders/<int:order_id>/reassign/', adm.reassign_order, name='adm_reassign_order'),
    path('orders/<int:order_id>/auto-reassign/', adm.auto_reassign_order, name='adm_auto_reassign_order'),
    # Returns & reverse pickup
    path('returns/', return_admin_views.return_list, name='adm_return_list'),
    path('returns/<str:return_id>/', return_admin_views.return_detail, name='adm_return_detail'),
    path('returns/<str:return_id>/refresh-rates/', return_admin_views.refresh_rates, name='adm_return_refresh_rates'),
    path('returns/<str:return_id>/sync-tracking/', return_admin_views.sync_tracking, name='adm_return_sync_tracking'),
    path('returns/<str:return_id>/retry-booking/', return_admin_views.retry_booking, name='adm_return_retry_booking'),
    path('returns/<str:return_id>/update-status/', return_admin_views.update_status, name='adm_return_update_status'),
    path('returns/<str:return_id>/mark-pickup/', return_admin_views.mark_pickup, name='adm_return_mark_pickup'),
    path('marketing/', adm.marketing, name='adm_marketing'),
    path('reports/', adm.reports, name='adm_reports'),
    # Website content management
    path('website/', adm.website_content, name='adm_website_content'),
    path('website/banner/create/', adm.banner_create, name='adm_banner_create'),
    path('website/banner/<int:banner_id>/edit/', adm.banner_edit, name='adm_banner_edit'),
    path('website/banner/<int:banner_id>/delete/', adm.banner_delete, name='adm_banner_delete'),
    path('website/section/create/', adm.section_create, name='adm_section_create'),
    path('website/section/<int:section_id>/edit/', adm.section_edit, name='adm_section_edit'),
    path('website/section/<int:section_id>/delete/', adm.section_delete, name='adm_section_delete'),
    # Settings → General / Integrations / API Keys Management
    path('settings/', integration_views.general_settings, name='adm_general_settings'),
    path('settings/integrations/', integration_views.integrations_list, name='adm_integrations'),
    path('settings/integrations/<slug:slug>/', integration_views.integration_detail, name='adm_integration_detail'),
    path('settings/api-keys/', api_key_views.api_key_list, name='adm_api_key_list'),
    path('settings/api-keys/<int:config_id>/', api_key_views.api_key_detail, name='adm_api_key_detail'),
]

admin_urls = [
    path('', admin_views.dashboard, name='admin_dashboard'),
    path('products/add/', admin_views.add_product, name='admin_add_product'),
    path('products/', admin_views.product_list, name='admin_product_list'),
    path('variants/', admin_views.product_variants, name='admin_product_variants'),
    path('barcode-search/', admin_views.barcode_search, name='admin_barcode_search'),
    path('bulk-stock/', admin_views.bulk_stock_update, name='admin_bulk_stock_update'),
    path('delisted/', admin_views.delisted_products, name='admin_delisted_products'),
    path('import/', admin_views.import_products, name='admin_import_products'),
    path('download-sample/', admin_views.download_sample, name='admin_download_sample'),
    path('import-logs/', admin_views.import_logs, name='admin_import_logs'),
    path('import-logs/<int:log_id>/errors/', admin_views.download_error_report, name='admin_download_errors'),
    path('product/<int:product_id>/<slug:action>/', admin_views.product_action, name='admin_product_action'),
]

urlpatterns = [
    path('branch-inventory/', admin_views.branch_inventory, name='admin_branch_inventory'),
    # Store-scoped views take precedence over the existing global admin views.
    path('dashboard/select-store/', rbac.select_store, name='rbac_select_store'),
    path('dashboard/orders/', rbac.orders, name='rbac_orders'),
    path('dashboard/orders/<int:order_id>/', rbac.order_detail, name='rbac_order_detail'),
    path('dashboard/orders/<int:order_id>/status/', rbac.order_status_update, name='rbac_order_status'),
    path('dashboard/orders/<int:order_id>/create-shipment/', rbac.order_create_shipment, name='rbac_order_create_shipment'),
    path('dashboard/orders/<int:order_id>/retry-shipment/', rbac.order_retry_shipment, name='rbac_order_retry_shipment'),
    path('dashboard/orders/<int:order_id>/sync-tracking/', rbac.order_sync_tracking, name='rbac_order_sync_tracking'),
    path('dashboard/orders/<slug:status>/', rbac.orders, name='rbac_orders_status'),
    path('dashboard/reports/', rbac.reports, name='rbac_reports'),
    path('dashboard/reports/sales-export/', rbac.sales_export, name='rbac_sales_export'),
    path('dashboard/products/', rbac.products, name='rbac_products'),
    path('dashboard/products/stock-export/', rbac.stock_export, name='rbac_stock_export'),
    # Public pages
    path('', views.home, name='home'),
    path('newsletter/subscribe/', views.newsletter_subscribe, name='newsletter_subscribe'),
    path('products/', views.product_list, name='product_list'),
    path('product/<int:product_id>/', views.product_detail, name='product_detail'),
    path('product/<int:product_id>/<slug:slug>/', views.product_detail, name='product_detail_slug'),
    path('p/<slug:slug>/', views.product_detail, name='product_detail_slug_only'),
    path('search/', views.search_results, name='search_results'),
    path('contact/', views.contact, name='contact'),
    path('brands/', views.brand_list, name='brand_list'),
    path('brand/<slug:slug>/', views.brand_detail, name='brand_detail'),
    
    # Marketplace sections
    path('men/', views.gender_section, {'gender': 'men'}, name='men_section'),
    path('women/', views.gender_section, {'gender': 'women'}, name='women_section'),
    path('kids/', views.gender_section, {'gender': 'kids'}, name='kids_section'),
    path('gender/<slug:gender>/', views.gender_section, name='gender_section'),
    
    # AJAX Variant API
    path('api/new-arrivals/', views.home_new_arrivals, name='new_arrivals_api'),
    path('get-variant/', views.get_variant, name='get_variant'),
    path('get-available-sizes/', views.get_available_sizes, name='get_available_sizes'),
    path('get-available-colors/', views.get_available_colors, name='get_available_colors'),
    path('wishlist-count/', views.get_wishlist_count, name='wishlist_count'),

    # REST-style variant API (product-based)
    path('api/product/<int:product_id>/colors/', api_views.api_product_colors, name='api_product_colors'),
    path('api/product/<int:product_id>/sizes/', api_views.api_product_sizes, name='api_product_sizes'),
    path('api/product/<int:product_id>/variant/', api_views.api_product_variant, name='api_product_variant'),

    # SKU-based variant API
    path('api/product-variants/<str:sku>/<str:color_name>/', views.product_variants_by_sku, name='product_variants_by_sku'),
    path('api/product-colors/<str:sku>/', views.product_colors_by_sku, name='product_colors_by_sku'),
    
    # Authentication
    path('login/', views.user_login, name='login'),
    path('login-otp/', views.login_otp, name='login_otp'),
    path('verify-otp/', views.verify_otp_login, name='verify_otp_login'),
    path('admin-login/', views.admin_login, name='admin_login'),
    path('store-dashboard/', views.store_dashboard, name='store_dashboard'),

    # Store Portal (new dashboard for store users)
    path('store/', store_dash.home, name='store_dashboard_home'),
    path('store/orders/', store_dash.orders, name='store_dashboard_orders'),
    path('store/order/<int:order_id>/', store_dash.order_detail, name='store_dashboard_order_detail'),
    path('store/inventory/', store_dash.inventory, name='store_dashboard_inventory'),
    path('store/barcode/', store_dash.barcode_search, name='store_dashboard_barcode'),

    path('signup/', views.signup, name='signup'),
    path('logout/', views.logout_view, name='logout'),
    path('forgot-password/', views.forgot_password, name='forgot_password'),
    path('reset-password/<uidb64>/<token>/', views.reset_password, name='reset_password'),
    
    # User features
    path('cart/', views.cart, name='cart'),
    path('add-to-cart/<int:product_id>/', views.add_to_cart, name='add_to_cart'),
    path('update-cart/<int:item_id>/', views.update_cart, name='update_cart'),
    path('clear-cart/', views.clear_cart, name='clear_cart'),
    path('checkout/', views.checkout, name='checkout'),
    path('payment/checkout/<str:order_number>/', views.payment_checkout, name='payment_checkout'),
    path('payment/success/', views.payment_success, name='payment_success'),
    path('payment/retry/<str:order_number>/', views.payment_retry, name='payment_retry'),
    path('order-success/<str:order_number>/', views.order_success, name='order_success'),
    path('order/<str:order_number>/cancel/', views.cancel_order, name='cancel_order'),
    path('track-order/<str:order_number>/', views.track_order, name='track_order'),
    path('shiprocket-webhook/', views.shiprocket_webhook, name='shiprocket_webhook'),

    # ── Returns & Reverse Pickup (always linked to the original order) ──
    path('returns/request/<str:order_number>/', return_views.request_return, name='return_request'),
    path('returns/<str:return_id>/select-partner/', return_views.select_return_partner, name='return_select_partner'),
    path('returns/<str:return_id>/payment/', return_views.return_payment, name='return_payment'),
    path('returns/<str:return_id>/payment/checkout/', return_views.return_payment_checkout, name='return_payment_checkout'),
    path('returns/<str:return_id>/payment/retry/', return_views.retry_return_payment, name='return_retry_payment'),
    path('returns/<str:return_id>/payment/callback/', return_views.return_payment_callback, name='return_payment_callback'),
    path('returns/<str:return_id>/', return_views.return_detail, name='return_detail'),

    
    # Wishlist
    path('wishlist/', views.wishlist, name='wishlist'),
    path('add-to-wishlist/<int:product_id>/', views.add_to_wishlist, name='add_to_wishlist'),
    path('remove-from-wishlist/<int:product_id>/', views.remove_from_wishlist, name='remove_from_wishlist'),
    
    # Reviews
    path('add-review/<int:product_id>/', views.add_review, name='add_review'),
    
    # Admin Dashboard (new)
    path('dashboard/', include(dashboard_urls)),
    # Admin (legacy redirect)
    path('admin-dashboard/', RedirectView.as_view(pattern_name='admin_dashboard', permanent=True)),
    # Admin product management
    path('admin/', include(admin_urls)),
    
    # Profile Dashboard
    path('profile/', views.profile, name='profile'),
    path('profile/wishlist/', views.profile, name='profile_wishlist'),
    path('profile/orders/', views.profile, name='profile_orders'),
    path('profile/addresses/', views.profile, name='profile_addresses'),
    path('profile/wallet/', views.profile, name='profile_wallet'),
    path('profile/refer/', views.profile, name='profile_refer'),
    path('profile/help/', views.profile, name='profile_help'),
    path('profile/change-password/', views.profile, name='profile_change_password'),
    
    # Profile AJAX
    path('profile/address/<int:address_id>/delete/', views.address_delete, name='address_delete'),
    path('profile/address/<int:address_id>/set-default/', views.address_set_default, name='address_set_default'),
    
    # ── REST API v1 ──
    path('api/v1/', include(api_urls)),

    # ── Integrations API (documented /api/admin/... paths) ──
    path('api/admin/integrations/', include(integration_api_urls)),
    
    # ── Order Invoice ──
    path('order/<str:order_number>/invoice/', views.download_invoice, name='download_invoice'),

    # ── Chatbot API ──
    path('api/chatbot/', views.chatbot_api, name='chatbot_api'),
    # ---Test ---
    path('test/', views.shiprocket, name='shiprocket'),

]

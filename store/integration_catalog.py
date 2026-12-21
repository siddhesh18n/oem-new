"""Default integration catalogue.

Each entry is a declarative definition: the cards shown on the dashboard, the
fields rendered on the detail page, the legacy ``.env`` variable names used by
the existing services, and the connection-test strategy. Definitions are seeded
into the database once; administrators may edit or add integrations afterwards.
"""

from .integration_models import CATEGORY_CHOICES

CATEGORIES = [
    {'slug': 'sales', 'name': 'Sales Channels', 'icon': 'fas fa-store', 'color': '#2563eb',
     'description': 'Marketplaces and storefronts that sync orders and catalogues.'},
    {'slug': 'erp', 'name': 'ERP & Inventory', 'icon': 'fas fa-boxes-stacked', 'color': '#7c3aed',
     'description': 'Inventory, accounting and order-management systems.'},
    {'slug': 'courier', 'name': 'Couriers & Shipping', 'icon': 'fas fa-truck', 'color': '#ea580c',
     'description': 'Shipping partners, rate checks and shipment tracking.'},
    {'slug': 'payment', 'name': 'Payments', 'icon': 'fas fa-credit-card', 'color': '#059669',
     'description': 'Payment gateways and payout providers.'},
    {'slug': 'sms', 'name': 'SMS & Communication', 'icon': 'fas fa-comments', 'color': '#0891b2',
     'description': 'SMS, WhatsApp, email and notification services.'},
    {'slug': 'custom', 'name': 'Custom Integrations', 'icon': 'fas fa-plug', 'color': '#64748b',
     'description': 'Integrations added by your administrators.'},
]

CATEGORY_LABELS = dict(CATEGORY_CHOICES)


def field(key, label, field_type='text', required=True, secret=False, env='',
          default='', help_text='', choices=None, placeholder=''):
    return {
        'key': key,
        'label': label,
        'type': field_type,
        'required': required,
        'secret': secret,
        'env': env,
        'default': default,
        'help': help_text,
        'choices': choices or [],
        'placeholder': placeholder,
    }


ENVIRONMENT_FIELD = field(
    'environment', 'Environment', 'select', required=True, secret=False,
    choices=['development', 'production'], default='development',
    help_text='Testing uses sandbox/test endpoints where available.',
)


def api_endpoint(default='', env='', help_text='Provider API base URL.'):
    return field('api_endpoint', 'API Endpoint', 'url', required=False, secret=False,
                 env=env, default=default, help_text=help_text)


CATALOG = [
    # ── Sales Channels ────────────────────────────────────────────────────
    {
        'slug': 'shopify', 'name': 'Shopify', 'category': 'sales', 'provider': 'Shopify Inc.',
        'logo_text': 'SH', 'logo_icon': 'fab fa-shopify', 'logo_color': '#16a34a',
        'description': 'Sync products, orders and inventory with a Shopify store.',
        'api_endpoint': 'https://{store}.myshopify.com/admin/api/2024-10',
        'test': 'shopify',
        'fields': [
            field('store_domain', 'Shopify Store Domain', required=True, secret=False,
                  env='SHOPIFY_STORE_DOMAIN', placeholder='your-store.myshopify.com'),
            field('api_key', 'Admin API Key', 'password', required=True, secret=True, env='SHOPIFY_API_KEY'),
            field('api_secret', 'Admin API Secret', 'password', required=False, secret=True, env='SHOPIFY_API_SECRET'),
            field('access_token', 'Admin Access Token', 'password', required=False, secret=True, env='SHOPIFY_ACCESS_TOKEN'),
            field('api_version', 'API Version', required=False, secret=False, env='SHOPIFY_API_VERSION', default='2024-10'),
            api_endpoint(env='SHOPIFY_API_URL'),
            ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'amazon', 'name': 'Amazon', 'category': 'sales', 'provider': 'Amazon Seller Central',
        'logo_text': 'AM', 'logo_icon': 'fab fa-amazon', 'logo_color': '#131921',
        'description': 'Manage Seller Central orders, feeds and inventory.',
        'api_endpoint': 'https://sellingpartnerapi-na.amazon.com',
        'test': 'generic',
        'fields': [
            field('seller_id', 'Seller ID', required=True, secret=False, env='AMAZON_SELLER_ID'),
            field('access_key', 'AWS Access Key', 'password', required=True, secret=True, env='AMAZON_ACCESS_KEY'),
            field('secret_key', 'AWS Secret Key', 'password', required=True, secret=True, env='AMAZON_SECRET_KEY'),
            field('refresh_token', 'Refresh Token', 'password', required=False, secret=True, env='AMAZON_REFRESH_TOKEN'),
            field('marketplace_id', 'Marketplace ID', required=False, secret=False, env='AMAZON_MARKETPLACE_ID'),
            api_endpoint(env='AMAZON_API_URL'),
            ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'other-marketplace', 'name': 'Other Marketplace', 'category': 'sales',
        'provider': 'Custom marketplace', 'logo_text': 'MP', 'logo_icon': 'fas fa-store',
        'logo_color': '#2563eb', 'description': 'Connect any additional marketplace API.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('api_secret', 'API Secret', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },

    # ── ERP & Inventory ───────────────────────────────────────────────────
    {
        'slug': 'logic-erp', 'name': 'Logic ERP', 'category': 'erp', 'provider': 'Logic Software',
        'logo_text': 'LE', 'logo_icon': 'fas fa-boxes-stacked', 'logo_color': '#7c3aed',
        'description': 'Sync stock, GST invoices and purchase orders with Logic ERP.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('company_id', 'Company ID', required=True, secret=False),
            field('username', 'Username', required=True, secret=False),
            field('password', 'Password', 'password', required=True, secret=True),
            field('api_key', 'API Key', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'easyecom', 'name': 'EasyEcom', 'category': 'erp', 'provider': 'EasyEcom',
        'logo_text': 'EE', 'logo_icon': 'fas fa-boxes-stacked', 'logo_color': '#7c3aed',
        'description': 'Multi-channel inventory and warehouse synchronisation.',
        'api_endpoint': 'https://api.easyecom.io', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('api_secret', 'API Secret', 'password', required=False, secret=True),
            api_endpoint(env='EASYECOM_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'unicommerce', 'name': 'Unicommerce', 'category': 'erp', 'provider': 'Unicommerce',
        'logo_text': 'UC', 'logo_icon': 'fas fa-boxes-stacked', 'logo_color': '#7c3aed',
        'description': 'Order and inventory management across sales channels.',
        'api_endpoint': 'https://api.unicommerce.com', 'test': 'generic',
        'fields': [
            field('workspace', 'Workspace / Tenant', required=True, secret=False),
            field('access_token', 'Access Token', 'password', required=True, secret=True),
            field('client_id', 'Client ID', required=False, secret=False),
            field('client_secret', 'Client Secret', 'password', required=False, secret=True),
            api_endpoint(env='UNICOMMERCE_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'fynd', 'name': 'Fynd', 'category': 'erp', 'provider': 'Fynd',
        'logo_text': 'FY', 'logo_icon': 'fas fa-boxes-stacked', 'logo_color': '#7c3aed',
        'description': 'Unified commerce, inventory and order operations.',
        'api_endpoint': 'https://api.fynd.com', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('api_secret', 'API Secret', 'password', required=True, secret=True),
            field('company_id', 'Company ID', required=False, secret=False),
            api_endpoint(env='FYND_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'other-erp', 'name': 'Other ERP', 'category': 'erp', 'provider': 'Custom ERP',
        'logo_text': 'ERP', 'logo_icon': 'fas fa-boxes-stacked', 'logo_color': '#7c3aed',
        'description': 'Connect an additional ERP or inventory provider.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('api_secret', 'API Secret', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },

    # ── Couriers & Shipping ───────────────────────────────────────────────
    {
        'slug': 'shiprocket', 'name': 'Shiprocket', 'category': 'courier', 'provider': 'Shiprocket',
        'logo_text': 'SR', 'logo_icon': 'fas fa-truck', 'logo_color': '#f97316',
        'description': 'Primary shipping partner used for order fulfilment and tracking.',
        'api_endpoint': 'https://apiv2.shiprocket.in/v1/external', 'test': 'shiprocket',
        'fields': [
            field('email', 'Email / Username', 'email', required=False, secret=False,
                  env='SHIPROCKET_EMAIL', help_text='Use a dedicated Shiprocket API user.'),
            field('password', 'Password', 'password', required=False, secret=True, env='SHIPROCKET_PASSWORD'),
            field('api_token', 'API Token', 'password', required=False, secret=True,
                  env='SHIPROCKET_API_TOKEN', help_text='When set, the token is preferred over email/password.'),
            api_endpoint(default='https://apiv2.shiprocket.in/v1/external'),
            ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'shiprocket-hyperlocal', 'name': 'Shiprocket Hyperlocal', 'category': 'courier',
        'provider': 'Shiprocket', 'logo_text': 'SRH', 'logo_icon': 'fas fa-motorcycle',
        'logo_color': '#f97316', 'description': 'Same-day and hyperlocal deliveries through Shiprocket.',
        'api_endpoint': 'https://apiv2.shiprocket.in/v1/external', 'test': 'shiprocket',
        'fields': [
            field('email', 'Email / Username', 'email', required=False, secret=False, env='SR_HYPERLOCAL_EMAIL'),
            field('password', 'Password', 'password', required=False, secret=True, env='SR_HYPERLOCAL_PASSWORD'),
            field('api_token', 'API Token', 'password', required=False, secret=True, env='SR_HYPERLOCAL_API_TOKEN'),
            api_endpoint(default='https://apiv2.shiprocket.in/v1/external'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'delhivery', 'name': 'Delhivery', 'category': 'courier', 'provider': 'Delhivery',
        'logo_text': 'DL', 'logo_icon': 'fas fa-truck', 'logo_color': '#dc2626',
        'description': 'Create shipments, fetch rates and track Delhivery orders.',
        'api_endpoint': 'https://api.delhivery.com', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True, env='DELHIVERY_API_KEY'),
            field('client_id', 'Client ID', required=False, secret=False, env='DELHIVERY_CLIENT_ID'),
            field('username', 'Username', required=False, secret=False, env='DELHIVERY_USERNAME'),
            field('password', 'Password', 'password', required=False, secret=True, env='DELHIVERY_PASSWORD'),
            api_endpoint(env='DELHIVERY_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'delhivery-hyperlocal', 'name': 'Delhivery Hyperlocal', 'category': 'courier',
        'provider': 'Delhivery', 'logo_text': 'DLH', 'logo_icon': 'fas fa-motorcycle',
        'logo_color': '#dc2626', 'description': 'Quick-commerce and hyperlocal delivery API.',
        'api_endpoint': 'https://api.delhivery.com', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True, env='DELHIVERY_HL_API_KEY'),
            field('username', 'Username', required=False, secret=False, env='DELHIVERY_HL_USERNAME'),
            field('password', 'Password', 'password', required=False, secret=True, env='DELHIVERY_HL_PASSWORD'),
            api_endpoint(env='DELHIVERY_HL_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'dtdc', 'name': 'DTDC', 'category': 'courier', 'provider': 'DTDC Express',
        'logo_text': 'DT', 'logo_icon': 'fas fa-truck', 'logo_color': '#dc2626',
        'description': 'Domestic and international courier booking and tracking.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('username', 'Username', required=False, secret=False),
            field('password', 'Password', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'blue-dart', 'name': 'Blue Dart', 'category': 'courier', 'provider': 'Blue Dart Express',
        'logo_text': 'BD', 'logo_icon': 'fas fa-truck', 'logo_color': '#1d4ed8',
        'description': 'Express logistics shipment creation and tracking.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('username', 'Username', required=False, secret=False),
            field('password', 'Password', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'dhl', 'name': 'DHL', 'category': 'courier', 'provider': 'DHL Express',
        'logo_text': 'DHL', 'logo_icon': 'fas fa-truck', 'logo_color': '#facc15',
        'description': 'International express shipping and rate requests.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('client_id', 'Client ID', required=False, secret=False),
            field('client_secret', 'Client Secret', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'fedex', 'name': 'FedEx', 'category': 'courier', 'provider': 'FedEx',
        'logo_text': 'FX', 'logo_icon': 'fas fa-truck', 'logo_color': '#4f46e5',
        'description': 'FedEx rates, shipments and tracking.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('secret_key', 'Secret Key', 'password', required=True, secret=True),
            field('account_number', 'Account Number', required=False, secret=False),
            field('meter_number', 'Meter Number', required=False, secret=False),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'india-post', 'name': 'India Post', 'category': 'courier', 'provider': 'India Post',
        'logo_text': 'IP', 'logo_icon': 'fas fa-envelope', 'logo_color': '#1d4ed8',
        'description': 'Postal shipment booking and tracking services.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('client_id', 'Client ID', required=True, secret=False),
            field('client_secret', 'Client Secret', 'password', required=True, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'shadowfax', 'name': 'Shadowfax', 'category': 'courier', 'provider': 'Shadowfax',
        'logo_text': 'SF', 'logo_icon': 'fas fa-motorcycle', 'logo_color': '#0891b2',
        'description': 'Hyperlocal and same-day delivery network.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('api_secret', 'API Secret', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'borzo', 'name': 'Borzo', 'category': 'courier', 'provider': 'Borzo',
        'logo_text': 'BZ', 'logo_icon': 'fas fa-motorcycle', 'logo_color': '#be123c',
        'description': 'On-demand courier bookings and live tracking.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'dunzo', 'name': 'Dunzo', 'category': 'courier', 'provider': 'Dunzo',
        'logo_text': 'DZ', 'logo_icon': 'fas fa-motorcycle', 'logo_color': '#059669',
        'description': 'Local delivery partner for pickups and drops.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('api_secret', 'API Secret', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'other-courier', 'name': 'Other Courier', 'category': 'courier', 'provider': 'Custom courier',
        'logo_text': 'CO', 'logo_icon': 'fas fa-truck', 'logo_color': '#ea580c',
        'description': 'Connect any additional courier or shipping API.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('api_secret', 'API Secret', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },

    # ── Payments ──────────────────────────────────────────────────────────
    {
        'slug': 'cashfree', 'name': 'Cashfree', 'category': 'payment', 'provider': 'Cashfree Payments',
        'logo_text': 'CF', 'logo_icon': 'fas fa-credit-card', 'logo_color': '#4f46e5',
        'description': 'Payment links, checkout and order-status verification.',
        'api_endpoint': 'https://sandbox.cashfree.com/pg', 'test': 'cashfree',
        'fields': [
            field('app_id', 'App ID', required=True, secret=False, env='CASHFREE_APP_ID'),
            field('secret_key', 'Secret Key', 'password', required=True, secret=True, env='CASHFREE_SECRET_KEY'),
            api_endpoint(default='https://sandbox.cashfree.com/pg', env='CASHFREE_API_URL'),
            ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'cashfree-merchant', 'name': 'Cashfree Merchant', 'category': 'payment',
        'provider': 'Cashfree Payments', 'logo_text': 'CFM', 'logo_icon': 'fas fa-building',
        'logo_color': '#4f46e5', 'description': 'Merchant-specific settlement and payout API credentials.',
        'api_endpoint': 'https://sandbox.cashfree.com/pg', 'test': 'cashfree',
        'fields': [
            field('merchant_id', 'Merchant ID', required=True, secret=False, env='CASHFREE_MERCHANT_ID'),
            field('app_id', 'App ID', required=True, secret=False, env='CASHFREE_APP_ID'),
            field('secret_key', 'Secret Key', 'password', required=True, secret=True, env='CASHFREE_SECRET_KEY'),
            api_endpoint(default='https://sandbox.cashfree.com/pg', env='CASHFREE_API_URL'),
            ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'razorpay', 'name': 'Razorpay', 'category': 'payment', 'provider': 'Razorpay',
        'logo_text': 'RZ', 'logo_icon': 'fas fa-credit-card', 'logo_color': '#0ea5e9',
        'description': 'Legacy payment gateway credentials and webhooks.',
        'api_endpoint': 'https://api.razorpay.com/v1', 'test': 'generic',
        'fields': [
            field('key_id', 'Key ID', required=True, secret=False),
            field('key_secret', 'Key Secret', 'password', required=True, secret=True),
            api_endpoint(env='RAZORPAY_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'paytm', 'name': 'Paytm', 'category': 'payment', 'provider': 'Paytm',
        'logo_text': 'PT', 'logo_icon': 'fas fa-credit-card', 'logo_color': '#00baf2',
        'description': 'Paytm merchant payments and refunds.',
        'api_endpoint': 'https://securegw-stage.paytm.in', 'test': 'generic',
        'fields': [
            field('merchant_id', 'Merchant ID', required=True, secret=False),
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('secret_key', 'Secret Key', 'password', required=True, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'phonepe', 'name': 'PhonePe', 'category': 'payment', 'provider': 'PhonePe',
        'logo_text': 'PP', 'logo_icon': 'fas fa-mobile-screen', 'logo_color': '#5f259f',
        'description': 'UPI and wallet payments through PhonePe.',
        'api_endpoint': 'https://api-preprod.phonepe.com', 'test': 'generic',
        'fields': [
            field('merchant_id', 'Merchant ID', required=True, secret=False),
            field('salt_key', 'Salt Key', 'password', required=True, secret=True),
            field('salt_index', 'Salt Index', 'number', required=True, secret=False),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'payu', 'name': 'PayU', 'category': 'payment', 'provider': 'PayU',
        'logo_text': 'PU', 'logo_icon': 'fas fa-credit-card', 'logo_color': '#0ea5e9',
        'description': 'PayU money checkout and transaction status APIs.',
        'api_endpoint': 'https://test.payu.in', 'test': 'generic',
        'fields': [
            field('merchant_id', 'Merchant ID', required=True, secret=False),
            field('salt', 'Salt', 'password', required=True, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'cc-avenue', 'name': 'CC Avenue', 'category': 'payment', 'provider': 'CCAvenue',
        'logo_text': 'CC', 'logo_icon': 'fas fa-credit-card', 'logo_color': '#be123c',
        'description': ' Multi-option payment gateway credentials.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('merchant_id', 'Merchant ID', required=True, secret=False),
            field('access_code', 'Access Code', 'password', required=True, secret=True),
            field('secret_key', 'Working Key', 'password', required=True, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'stripe', 'name': 'Stripe', 'category': 'payment', 'provider': 'Stripe Inc.',
        'logo_text': 'ST', 'logo_icon': 'fab fa-stripe-s', 'logo_color': '#635bff',
        'description': 'Card payments, checkouts and webhook verification.',
        'api_endpoint': 'https://api.stripe.com/v1', 'test': 'generic',
        'fields': [
            field('publishable_key', 'Publishable Key', required=False, secret=False),
            field('secret_key', 'Secret Key', 'password', required=True, secret=True),
            field('webhook_secret', 'Webhook Secret', 'password', required=False, secret=True),
            api_endpoint(env='STRIPE_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'other-payment', 'name': 'Other Payment', 'category': 'payment', 'provider': 'Custom gateway',
        'logo_text': 'PG', 'logo_icon': 'fas fa-credit-card', 'logo_color': '#059669',
        'description': 'Connect any additional payment provider.',
        'api_endpoint': '', 'test': 'generic',
        'fields': [
            field('api_key', 'API Key', 'password', required=True, secret=True),
            field('api_secret', 'API Secret', 'password', required=False, secret=True),
            api_endpoint(), ENVIRONMENT_FIELD,
        ],
    },

    # ── SMS & Communication ───────────────────────────────────────────────
    {
        'slug': 'stpl-sms', 'name': 'STPL SMS', 'category': 'sms', 'provider': 'STPL',
        'logo_text': 'ST', 'logo_icon': 'fas fa-comment-dots', 'logo_color': '#0891b2',
        'description': 'Transactional SMS via SmartPing with DLT entity and template details.',
        'api_endpoint': 'https://pgapi.sparc.smartping.io/fe', 'test': 'stpl',
        'fields': [
            field('username', 'API Username', required=True, secret=False, env='STPL_USERNAME',
                  help_text='SmartPing login username (often ends with .trans or .pro).'),
            field('password', 'API Password', 'password', required=True, secret=True, env='STPL_PASSWORD',
                  help_text='SmartPing GUI login password.'),
            field('sender_header', 'Sender Header', required=True, secret=False, env='STPL_SENDER_ID',
                  help_text='DLT-registered sender header.'),
            field('entity_id', 'DLT Entity ID', required=False, secret=False, env='STPL_ENTITY_ID'),
            field('dlt_template_id', 'DLT Template ID', required=False, secret=False, env='STPL_DLT_TEMPLATE_ID'),
            field('api_key', 'API Key', 'password', required=True, secret=True, env='STPL_API_KEY',
                  help_text='Required STPL API key. SmartPing connection validation uses the username and password above.'),
            api_endpoint(default='https://pgapi.sparc.smartping.io/fe', env='STPL_API_ENDPOINT',
                         help_text='SmartPing API base URL. The connection test calls /api/v1/usermgmt/auth/token.'),
            ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'msg91', 'name': 'MSG91', 'category': 'sms', 'provider': 'MSG91',
        'logo_text': 'M91', 'logo_icon': 'fas fa-comment-dots', 'logo_color': '#0ea5e9',
        'description': 'OTP and transactional SMS delivery.',
        'api_endpoint': 'https://control.msg91.com/api/v5', 'test': 'generic',
        'fields': [
            field('auth_key', 'Auth Key', 'password', required=True, secret=True, env='MSG91_AUTH_KEY'),
            field('sender_id', 'Sender ID', required=False, secret=False, env='MSG91_SENDER_ID'),
            field('template_id', 'Template ID', required=False, secret=False, env='MSG91_TEMPLATE_ID'),
            field('entity_id', 'Entity ID', required=False, secret=False, env='MSG91_ENTITY_ID'),
            field('route', 'Route', required=False, secret=False, env='MSG91_ROUTE', default='Transactional'),
            api_endpoint(env='MSG91_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'twilio', 'name': 'Twilio', 'category': 'sms', 'provider': 'Twilio Inc.',
        'logo_text': 'TW', 'logo_icon': 'fab fa-twilio', 'logo_color': '#e11d48',
        'description': 'OTP and notification SMS used by the store login flow.',
        'api_endpoint': 'https://api.twilio.com/2010-04-01', 'test': 'twilio',
        'fields': [
            field('account_sid', 'Account SID', required=True, secret=False, env='TWILIO_ACCOUNT_SID'),
            field('api_key_sid', 'API Key SID', required=False, secret=False, env='TWILIO_API_KEY_SID'),
            field('api_key_secret', 'API Key Secret', 'password', required=False, secret=True, env='TWILIO_API_KEY_SECRET'),
            field('auth_token', 'Auth Token', 'password', required=False, secret=True, env='TWILIO_AUTH_TOKEN'),
            field('phone_number', 'Twilio Phone Number', required=False, secret=False, env='TWILIO_PHONE_NUMBER'),
            field('messaging_service_sid', 'Messaging Service SID', required=False, secret=False,
                  env='TWILIO_MESSAGING_SERVICE_SID'),
            api_endpoint(env='TWILIO_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'email-smtp', 'name': 'Email SMTP', 'category': 'sms', 'provider': 'SMTP / Email',
        'logo_text': '@', 'logo_icon': 'fas fa-envelope', 'logo_color': '#0f766e',
        'description': 'Outbound order, invoice and notification emails.',
        'api_endpoint': 'smtp.gmail.com:587', 'test': 'smtp',
        'fields': [
            field('smtp_host', 'SMTP Host', required=True, secret=False, env='EMAIL_HOST', default='smtp.gmail.com'),
            field('smtp_port', 'SMTP Port', 'number', required=True, secret=False, env='EMAIL_PORT', default='587'),
            field('username', 'Username / Email', required=True, secret=False, env='EMAIL_HOST_USER'),
            field('password', 'Password / App Password', 'password', required=True, secret=True, env='EMAIL_HOST_PASSWORD'),
            field('from_email', 'From Email', 'email', required=False, secret=False, env='DEFAULT_FROM_EMAIL'),
            field('encryption', 'Encryption', 'select', required=False, secret=False, env='EMAIL_ENCRYPTION',
                  default='tls', choices=['tls', 'ssl', 'none']),
            ENVIRONMENT_FIELD,
        ],
    },
    {
        'slug': 'whatsapp-api', 'name': 'WhatsApp API', 'category': 'sms', 'provider': 'Meta WhatsApp Cloud',
        'logo_text': 'WA', 'logo_icon': 'fab fa-whatsapp', 'logo_color': '#16a34a',
        'description': 'WhatsApp Cloud API notifications and order updates.',
        'api_endpoint': 'https://graph.facebook.com/v20.0', 'test': 'generic',
        'fields': [
            field('access_token', 'Access Token', 'password', required=True, secret=True, env='WHATSAPP_ACCESS_TOKEN'),
            field('phone_number_id', 'Phone Number ID', required=True, secret=False, env='WHATSAPP_PHONE_NUMBER_ID'),
            field('business_account_id', 'Business Account ID', required=False, secret=False,
                  env='WHATSAPP_BUSINESS_ID'),
            field('verify_token', 'Webhook Verify Token', 'password', required=False, secret=True,
                  env='WHATSAPP_VERIFY_TOKEN'),
            api_endpoint(env='WHATSAPP_API_URL'), ENVIRONMENT_FIELD,
        ],
    },
]

CATALOG_BY_SLUG = {entry['slug']: entry for entry in CATALOG}


def definition_for(integration):
    """Return the catalogue definition for a saved integration, if any."""
    if integration.is_custom:
        return None
    return CATALOG_BY_SLUG.get(integration.slug)


def fields_for(integration):
    """Return field definitions for a saved integration."""
    definition = definition_for(integration)
    if definition:
        return list(definition['fields'])
    return list(integration.fields_config or [])

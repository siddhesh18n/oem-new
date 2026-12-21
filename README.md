# TikTak Elegance - Luxury Watch Store

A professional, high-quality Django web application for a luxury watch e-commerce store.

## Features

### 🛍️ E-commerce Features
- **Product Catalog** with advanced filtering
- **Shopping Cart** with real-time updates
- **Wishlist** functionality
- **Order Management** system
- **Product Reviews** and ratings
- **Shiprocket** order creation, courier assignment, pickup, labels, invoices, and manifests
- **Smart Returns & Reverse Pickup** — returns stay linked to the original Order ID, with live
  partner rate comparison, a hidden ₹20 platform charge, online return-shipping payment,
  automated reverse AWB booking, tracking and email notifications

### 💳 Payment Integration
- **Razorpay** payment gateway
- Secure payment processing
- Order confirmation emails
- Payment status tracking

### 👥 User Management
- **User Registration** with validation
- **Admin Dashboard** with analytics
- **Separate Admin/User** panels
- **Password Reset** functionality

### 🎨 Professional Design
- **Responsive Bootstrap 5** design
- **Luxury-themed** UI/UX
- **Mobile-friendly** interface
- **Professional** branding

## Smart Returns & Reverse Pickup

Customers can request a return from **My Orders → Request Return** (delivered orders only).
The workflow never creates a second sales order or invoice:

1. `POST /returns/request/<order_number>/` creates a `ReturnRequest` pointing at the original
   `Order` and generates an internal `Return ID` (`RET…`) for tracking.
2. Live reverse-pickup rates are fetched from every provider listed in
   `settings.RETURN_SHIPPING_PROVIDERS` (Shiprocket is connected by default). Only partners
   serving the customer PIN code and supporting reverse pickup are offered, sorted by cost.
3. The customer selects a partner at `/returns/<return_id>/select-partner/`; the cheapest is
   preselected. The ₹20 platform charge is added to the logistics rate internally and shown
   only as part of the final "You pay" amount.
4. `/returns/<return_id>/payment/` collects the return shipping charge through Cashfree.
   Gateway orders are named `RET-<return_id>-<attempt>` and are recorded in
   `ReturnPaymentTransaction`. Verified payments are idempotent — no duplicate collection.
5. Only after a `PAID` confirmation does `return_service.book_reverse_pickup()` create the
   reverse shipment, assign an AWB, schedule pickup and fetch tracking. Booking failures are
   stored and can be retried from the admin panel.
6. Tracking moves through Return Requested → … → Return Completed. Emails are sent at every
   important stage; admins can monitor everything at `/dashboard/returns/`.

The Shiprocket adapter uses the documented reverse-pickup flow:
`GET /courier/serviceability/` (with `is_return=1` and `declared_value`),
`POST /orders/create/return`, `POST /courier/assign/awb` (with `is_return=1`),
`POST /courier/generate/pickup`, and `GET /courier/track/awb/{awb}`. No new
customer-facing sales order is created — the Shiprocket `order_id` is the internal
`RET…` return reference.

Additional logistics partners can be connected by implementing `ReturnShippingProvider`
(`store/services/return_shipping.py`) and adding its dotted path to `RETURN_SHIPPING_PROVIDERS`.
Only Shiprocket credentials exist in this repository (Razorpay is listed only as a payment
SDK), so Shiprocket is the only connected provider by default. The hidden charge is
configurable with `RETURN_PLATFORM_CHARGE` (default `20.00`). If your Shiprocket account
requires a warehouse ID on return orders, set `SHIPROCKET_REVERSE_PICKUP_LOCATION_ID`;
the fallback warehouse address settings are `SHIPROCKET_REVERSE_WAREHOUSE_NAME`,
`..._ADDRESS`, `..._CITY`, `..._STATE`, `..._COUNTRY`, `..._PHONE` and `..._EMAIL`.

## Installation

### Prerequisites
- Python 3.8+
- Django 4.2+
- SQLite (or PostgreSQL for production)

### Quick Setup

1. **Clone/Download** the project files
2. **Create virtual environment**:
   ```bash
   python -m venv venv
   source venv/bin/activate  # Windows: venv\Scripts\activate
   ```

### Login OTP (Email + Twilio SMS)

`/login-otp/` accepts either the registered email address or mobile number.
It emails a one-time code to the account address and, when the user has a
mobile number on their profile, sends the same code by SMS through Twilio.
Both channels are optional in the sense that login still works when SMS is
unavailable, but configure at least one sender:

```env
TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_API_KEY_SID=SKxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_API_KEY_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
# Optional: used instead of the API key pair when set.
TWILIO_AUTH_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
# Sender: set one of the following.
TWILIO_PHONE_NUMBER=+12025550123
TWILIO_MESSAGING_SERVICE_SID=MGxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
# Used to turn local numbers such as 9876543210 into E.164.
TWILIO_DEFAULT_COUNTRY_CODE=+91
```

After updating `.env`, verify delivery with:

```bash
python manage.py send_test_sms +919876543210
```

Codes expire after 10 minutes, are single-use, and only the newest code is
accepted. SMS failures are logged and never block email OTP delivery.

### Chatbot (Groq)

Set `GROQ_API_KEY` in the project's `.env` file to enable LangChain chatbot
replies. `GROQ_MODEL` is optional and defaults to `openai/gpt-oss-120b`.
Model IDs are normalized to lowercase before they are sent to Groq.
The admin dashboard chatbot can generate read-only SQL reports over product,
variant, store inventory, store, order, and order-item data. Customer contact
details and other unapproved columns are not available to generated reports.

### Shiprocket

Configure Shiprocket credentials in the environment (`SHIPROCKET_EMAIL` and
`SHIPROCKET_PASSWORD`, or `SHIPROCKET_API_TOKEN`). The optional
`SHIPROCKET_PICKUP_POSTCODE` and `SHIPROCKET_PACKAGE_LENGTH`,
`SHIPROCKET_PACKAGE_BREADTH`, `SHIPROCKET_PACKAGE_HEIGHT`, and
`SHIPROCKET_PACKAGE_WEIGHT` settings control courier serviceability and parcel
details; defaults are `110001`, `10`, `10`, `10`, and `0.5` respectively.

For store-allocated orders, the app creates or updates the assigned store's
Shiprocket pickup location from its manager name, contact number, email, and
address before creating the shipment. Set the store's **Shiprocket Pickup
Location** name, or leave it blank to use its store code/ID. The Shiprocket API
user must be permitted to manage pickup locations, and each store must have a
complete address, city, state, six-digit PIN code, email, and valid mobile
number.

From an allocated order's admin detail page, use **Pack Order & Create
Shipment**. The integration sends the saved order/customer data, creates the
Shiprocket order, auto-assigns a courier, and attempts pickup, manifest, label,
and invoice generation. Returned Shiprocket IDs and document URLs are saved on
the order. If courier assignment fails after order creation, use **Retry
Shipment Processing** rather than creating a duplicate Shiprocket order.

#### Automatic tracking sync

The customer tracking page and the admin/store **Sync Tracking** actions fetch
the latest Shiprocket status on demand. To refresh statuses without waiting for
a page visit, schedule the management command periodically:

```bash
python manage.py sync_shiprocket_status
```

For example, a cron entry running every 30 minutes:

```
*/30 * * * * cd /path/to/watch_store_project && /path/to/venv/bin/python manage.py sync_shiprocket_status
```

### Store and Branch Inventory

Apply database changes with `python manage.py migrate`. Map each branch to its
store from **Branch Inventory** (`/branch-inventory/`). Mapped branch quantities
are added to that store's `StoreInventory` totals and are reflected in the
store, admin, and storefront inventory views. Order allocation uses
saleable store stock first, then issues any remaining quantity from mapped
branch stock.

### Store-Scoped Dashboard Access

Install the existing dependencies (including `openpyxl` for XLSX reports) and
apply the additive schema/data migration:

```bash
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py test store.test_store_rbac store.tests
```

The migration creates `UserStoreAccess` records for existing `Store.user`
assignments as active Store Manager access; it does not remove or rewrite
existing stores, orders, products, or stock. New or additional permissions
can be assigned by a global administrator in Django Admin under **Store /
User store accesses**. Each user/store pair is unique. Supported roles are
Admin, Store Manager, and Store User; store roles are limited to their active
assigned stores. Superusers and unassigned staff administrators retain global
administrative access.

Store accounts sign in at `/login/`. A user with one active store is sent
directly to its Orders dashboard; a user with multiple active stores must
select one and may switch only among assigned stores. The allowed store
dashboard pages are `/dashboard/orders/`, `/dashboard/reports/`, and
`/dashboard/products/`. Reports provide date filters and CSV/XLSX exports.
Stock quantities combine the selected store's inventory rows with stock from
its active mapped branches without aggregating other stores.

The current schema records order-item prices and a whole-order `returned`
status, but does not record partial-return quantities or item-level refund
amounts. Accordingly, sales exports use saved order-item selling prices, and a
returned order is reported as a full return of its saved line amounts; partial
refund values cannot be reconstructed from existing data.

### Storefront Homepage

The storefront homepage uses the first three active **Home Banners** as its
responsive hero slides, including each banner's optional mobile image. Manage
homepage story/editorial content with **Home Sections** in Django Admin; sections
at the bottom position appear under “Stories & inspiration”. Product cards,
collections, category tiles, brand links, and the lookbook use active catalog
records and their existing images.

Apply `python manage.py migrate` to create the newsletter subscriber table. The
homepage signup requires explicit consent and stores normalized email addresses
in Django Admin under **Newsletter subscribers**. Duplicate subscriptions are
handled without creating duplicate records. This project currently collects
subscriptions; sending campaign emails requires a separate mailing service
integration.#   T A B - S p o r t s  
 "# oem-new" 

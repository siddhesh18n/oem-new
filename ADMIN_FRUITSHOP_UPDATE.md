# OWNEATMART Fruit-Shop Admin Dashboard Update

This update adapts the existing admin dashboard for a dry-fruits / fruit-shop catalogue while retaining existing Django models, URLs, orders, customers, inventory records, integrations and legacy product variants.

## What changed

- Rebranded the dashboard sidebar from TAB Sports to OWNEATMART.
- Applied a botanical-green, cream and muted-gold admin theme.
- Added image upload and current-image preview for main categories and subcategories.
- Added Categories and Pack Weights navigation entries.
- Replaced product gender filtering/labels with pack-weight display.
- Reworked the dashboard product form to create weight-only variants (100g, 250g, 500g, 1kg, 2kg), each with its own price, MRP and stock.
- Retained existing colour/size variants; they are not deleted or migrated.
- Updated inventory and variant tables to show pack weight instead of apparel colour/size columns.
- Restricted the Pack Weights manager to gram/kilogram-style labels and allows adding more weights.

## Database and migration safety

No model fields or database schema were changed, so no new migration is required. Existing category records, product records, orders, customers, inventory rows and legacy variants are retained. The five standard pack-weight records are created lazily when an administrator opens the product form if they do not already exist.

## Apply to an existing local Windows checkout

1. Stop the Django server with `Ctrl+C`.
2. Make a backup copy of your project folder, especially `.env`, `db.sqlite3`, and `media/`.
3. Extract this update ZIP to a temporary folder.
4. Copy the contents of its `owneatmart-shop` folder over your existing project folder, allowing updated source files to replace old ones.
5. Do not delete or replace your existing `.env`, `db.sqlite3`, or `media/` folder. If asked to overwrite any of those, choose **No**.
6. Activate your existing virtual environment and run:

   ```powershell
   python manage.py check
   python manage.py runserver
   ```

7. Open `http://127.0.0.1:8000/dashboard/`.

Category images are managed at `http://127.0.0.1:8000/dashboard/categories/`.

## Notes

- Product pack weights are represented by the existing `Size` model and stored on `ProductVariant.size`; no database migration is necessary.
- Each enabled pack weight has independent price, MRP and stock values.
- Editing an existing product does not delete its existing variants. New weight-only variants use a null colour relation.
- The project's original integrations and order-management workflows are left in place.
- Run `python manage.py check` in the user's configured virtual environment before using this update. The packaging environment used to prepare this ZIP did not have Django installed and had no network access, so a full Django runtime check could not be performed here.

"""
Sample Excel Catalog Generator.

Generates a sample .xlsx file showing the expected import format.
"""

import io

SAMPLE_COLUMNS = [
    ('SKU', 'Product SKU used to find or create the product.'),
    ('Product', 'Product name.'),
    ('Parent_Category', 'Parent category name.'),
    ('Sub_Category', 'Sub-category name.'),
    ('Description', 'Product description.'),
    ('Barcode', 'Barcode for the product variant.'),
    ('Brand', 'Brand name.'),
    ('Tax_SGST', 'SGST tax percentage.'),
    ('Tax_CGST', 'CGST tax percentage.'),
    ('Tax_IGST', 'IGST tax percentage.'),
    ('Tax_CESS', 'CESS tax percentage.'),
    ('Store', 'Optional store ID for store inventory.'),
    ('Variant_id', 'Optional external variant ID.'),
    ('Variant_name', 'Variant or color name.'),
    ('Variant_SKU', 'Variant SKU.'),
    ('Price', 'Price before applying the discount amount.'),
    ('Discount', 'Discount amount.'),
    ('Stock', 'Available stock quantity.'),
    ('Image_URL_1', 'First product image URL.'),
    ('Image_URL_2', 'Second product image URL.'),
    ('Image_URL_3', 'Third product image URL.'),
    ('Image_URL_4', 'Fourth product image URL.'),
    ('Image_URL_5', 'Fifth product image URL.'),
    ('Image_URL_6', 'Sixth product image URL.'),
    ('Image_URL_7', 'Seventh product image URL.'),
    ('Gender', 'Men, Women, Kids, or Unisex.'),
    ('Sole_Material', 'Sole material.'),
    ('Marketer_Address', 'Marketer address.'),
    ('HSN_Code', 'GST HSN code.'),
    ('Collection_Name', 'Collection name.'),
    ('Warranty_Time_Period', 'Warranty period.'),
    ('Marketed_By', 'Marketed-by details.'),
    ('Manufacturer_detail', 'Manufacturer details.'),
    ('Imported_By', 'Importer details.'),
    ('Upper_Material', 'Upper material.'),
    ('Size_Type', 'Size type.'),
    ('Article', 'Article or article number.'),
    ('Size_Chart', 'Size chart URL.'),
    ('Product_Details', 'Additional product details.'),
    ('Length', 'Product length.'),
    ('Height', 'Product height.'),
    ('Breadth', 'Product breadth.'),
    ('Dimensions_in_cms', 'Product dimensions in centimeters.'),
    ('Country_Origin', 'Country of origin.'),
    ('Weight', 'Product weight.'),
    ('Variant_Meta_Weight', 'Variant metadata weight.'),
    ('Variant_Meta_Length', 'Variant metadata length.'),
    ('Variant_Meta_Height', 'Variant metadata height.'),
    ('Variant_Meta_Breadth', 'Variant metadata breadth.'),
    ('Variant_Meta_Dimensions_in_cms', 'Variant metadata dimensions in centimeters.'),
    ('Variant_Meta_Country_Origin', 'Variant metadata country of origin.'),
    ('Product_Properties_Size', 'Product size.'),
    ('Product_Properties_Color', 'Product color.'),
    ('Branch_Id', 'Optional branch name or ID.'),
]

SAMPLE_ROWS = [
    {
        'SKU': 'NWD001',
        'Product': 'Nike Wildhorse 8 Trail Running Shoes',
        'Parent_Category': 'Footwear',
        'Sub_Category': 'Trail Running',
        'Description': 'Durable trail running shoes with a high-traction outsole.',
        'Barcode': '194497883373',
        'Brand': 'Nike',
        'Tax_SGST': '9',
        'Tax_CGST': '9',
        'Tax_IGST': '0',
        'Tax_CESS': '0',
        'Variant_name': 'Black',
        'Variant_SKU': 'NWD001-BLK-UK7',
        'Price': '8495',
        'Discount': '1500',
        'Stock': '15',
        'Image_URL_1': 'https://picsum.photos/seed/nwd001a/400/400',
        'Image_URL_2': 'https://picsum.photos/seed/nwd001b/400/400',
        'Gender': 'Men',
        'Sole_Material': 'Rubber',
        'Marketer_Address': 'Mumbai, Maharashtra',
        'HSN_Code': '64029990',
        'Variant_id': 'EXT-NWD001-UK7',
        'Collection_Name': 'Trail Collection',
        'Warranty_Time_Period': '1 year',
        'Marketed_By': 'Example Sports India',
        'Manufacturer_detail': 'Example Footwear Ltd.',
        'Imported_By': 'Example Imports',
        'Upper_Material': 'Mesh',
        'Size_Type': 'UK',
        'Article': 'NWD001',
        'Size_Chart': 'https://example.com/size-chart',
        'Product_Details': 'Sample product details.',
        'Length': '30',
        'Height': '10',
        'Breadth': '20',
        'Dimensions_in_cms': '30 x 20 x 10',
        'Country_Origin': 'India',
        'Weight': '0.5',
        'Variant_Meta_Weight': '0.5',
        'Variant_Meta_Length': '30',
        'Variant_Meta_Height': '10',
        'Variant_Meta_Breadth': '20',
        'Variant_Meta_Dimensions_in_cms': '30 x 20 x 10',
        'Variant_Meta_Country_Origin': 'India',
        'Product_Properties_Size': 'UK-7',
        'Product_Properties_Color': 'Black',
    },
]


def generate_sample_excel(rows=None, instruction_rows=None, column_notes=None):
    """Generate a sample Excel file with headers and example data.

    With no arguments it builds the original sample (the test-suite relies on it).
    rows / instruction_rows / column_notes let other samples reuse the same layout.
    """
    sample_rows = SAMPLE_ROWS if rows is None else rows
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws_data = wb.active
    ws_data.title = 'Sample Catalog'

    header_font = Font(name='Calibri', bold=True, color='FFFFFF', size=11)
    header_fill = PatternFill(start_color='1E3A5F', end_color='1E3A5F', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin', color='B4C6E7'),
        right=Side(style='thin', color='B4C6E7'),
        top=Side(style='thin', color='B4C6E7'),
        bottom=Side(style='thin', color='B4C6E7'),
    )
    center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
    wrap_align = Alignment(vertical='top', wrap_text=True)

    # Info sheet
    ws_info = wb.create_sheet('Instructions', 0)
    wb.active = wb.index(ws_data)
    info_title_font = Font(name='Calibri', bold=True, size=14, color='1E3A5F')
    info_body_font = Font(name='Calibri', size=11)
    info_bold_font = Font(name='Calibri', bold=True, size=11)

    ws_info.merge_cells('A1:B1')
    ws_info['A1'] = 'Product Import - Instructions'
    ws_info['A1'].font = info_title_font

    instructions = [
        ('', ''),
        ('IMPORT RULES', ''),
        ('1. One SKU = One Product', 'Rows with the same SKU update the same product. Duplicates are never created.'),
        ('2. Color + Size = Variant', 'Each unique (SKU + Color + Size) creates a separate Product Variant.'),
        ('3. Barcode = Variant', 'Barcodes are also copied to the product record.'),
        ('4. Images', 'Image_URL_1 through Image_URL_7 are stored as product image URLs.'),
        ('5. Parent Category', 'Maps to Main Category (e.g. Footwear, Apparel). Auto-created if new.'),
        ('6. Child Category', 'Maps to Sub Category (e.g. Running, Sneakers). Auto-created if new.'),
        ('7. Product attributes', 'Material, warranty, dimensions, and variant metadata are stored on the product.'),
        ('8. Empty rows', 'Skipped automatically.'),
        ('', ''),
        ('REQUIRED COLUMNS', 'SKU, Product, Brand, Price, Stock'),
        ('', ''),
        ('COLUMN REFERENCE', ''),
    ]
    if instruction_rows is not None:
        instructions = instruction_rows
    for i, (label, value) in enumerate(instructions, start=3):
        ws_info.cell(row=i, column=1, value=label).font = info_bold_font
        ws_info.cell(row=i, column=2, value=value).font = info_body_font
    reference_row = len(instructions) + 3
    for column_number, (column_name, description) in enumerate(SAMPLE_COLUMNS, start=0):
        description = (column_notes or {}).get(column_name, description)
        current_row = reference_row + column_number + 1
        ws_info.cell(row=current_row, column=1, value=column_name).font = info_bold_font
        ws_info.cell(row=current_row, column=2, value=description).font = info_body_font
    ws_info.column_dimensions['A'].width = 30
    ws_info.column_dimensions['B'].width = 70

    # Data sheet
    ws = ws_data
    headers = [col[0] for col in SAMPLE_COLUMNS]
    for i, header in enumerate(headers, start=1):
        ws.column_dimensions[get_column_letter(i)].width = min(max(len(header) + 3, 16), 38)
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border

    for row_idx, row_data in enumerate(sample_rows, start=2):
        for col_idx, header in enumerate(headers, start=1):
            value = row_data.get(header, '')
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.font = Font(name='Calibri', size=10)
            cell.alignment = wrap_align
            cell.border = thin_border
            if row_idx % 2 == 0:
                cell.fill = PatternFill(start_color='F2F2F2', end_color='F2F2F2', fill_type='solid')

    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:{get_column_letter(len(headers))}{len(sample_rows) + 1}'

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


# ---------------------------------------------------------------------------
# Dry-fruit sample (this is what the admin "Download sample" button gives).
# ---------------------------------------------------------------------------
DRYFRUIT_SAMPLE_ROWS = [
    {
        'SKU': 'ALM001',
        'Product': 'Almonds (sample product)',
        'Parent_Category': 'Nuts',
        'Sub_Category': 'Almonds',
        'Description': 'Sample description. Replace with your own product text.',
        'Brand': 'OWNEATMART',
        'Variant_SKU': 'ALM001-250G',
        'Price': '500',
        'Discount': '50',
        'Stock': '20',
        'Product_Properties_Size': '250 g',
        'Country_Origin': 'India',
    },
    {
        'SKU': 'ALM001',
        'Product': 'Almonds (sample product)',
        'Parent_Category': 'Nuts',
        'Sub_Category': 'Almonds',
        'Description': 'Sample description. Replace with your own product text.',
        'Brand': 'OWNEATMART',
        'Variant_SKU': 'ALM001-500G',
        'Price': '950',
        'Discount': '100',
        'Stock': '15',
        'Product_Properties_Size': '500 g',
        'Country_Origin': 'India',
    },
]

DRYFRUIT_INSTRUCTIONS = [
    ('', ''),
    ('IMPORT RULES', ''),
    ('1. One SKU = One Product', 'Rows with the same SKU update the same product. Duplicates are never created.'),
    ('2. Pack size = Variant', 'Each unique (SKU + pack size) creates a separate variant. Use one row per pack size and leave Color empty.'),
    ('3. Barcode = Variant', 'Barcodes are also copied to the product record.'),
    ('4. Images', 'Image_URL_1 through Image_URL_7 are stored as product image URLs.'),
    ('5. Parent Category', 'Maps to Main Category (e.g. Nuts, Dried Fruits). Auto-created if new.'),
    ('6. Child Category', 'Maps to Sub Category (e.g. Almonds, Dates). Auto-created if new.'),
    ('7. Product attributes', 'Weight, country of origin and extra details are stored on the product.'),
    ('8. Empty rows', 'Skipped automatically.'),
    ('', ''),
    ('REQUIRED COLUMNS', 'SKU, Product, Price, Stock, Product_Properties_Size (the pack size, e.g. 250 g)'),
    ('PACK SIZE IS NEEDED', 'A product without a pack size cannot be added to the cart by customers.'),
    ('TAX AND HSN', 'Fill Tax_* and HSN_Code as advised by your accountant. The sample leaves them empty.'),
    ('', ''),
    ('COLUMN REFERENCE', ''),
]

DRYFRUIT_COLUMN_NOTES = {
    'Gender': 'Leave empty for dry fruits.',
    'Variant_name': 'Leave empty for dry fruits (used for colour).',
    'Product_Properties_Size': 'Pack size, e.g. 100 g, 250 g, 500 g, 1 kg.',
    'Product_Properties_Color': 'Leave empty for dry fruits.',
    'Sole_Material': 'Not used for dry fruits.',
    'Upper_Material': 'Not used for dry fruits.',
    'Size_Chart': 'Not used for dry fruits.',
    'Size_Type': 'Not used for dry fruits.',
    'Warranty_Time_Period': 'Not used for dry fruits.',
}


def generate_dryfruit_sample_excel():
    """Sample workbook for a dry-fruits catalogue (pack sizes instead of colours and shoe sizes)."""
    return generate_sample_excel(
        rows=DRYFRUIT_SAMPLE_ROWS,
        instruction_rows=DRYFRUIT_INSTRUCTIONS,
        column_notes=DRYFRUIT_COLUMN_NOTES,
    )

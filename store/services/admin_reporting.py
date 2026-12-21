import json
import re
import sqlite3
import time

from django.conf import settings
from django.db import connection, transaction

from store.models import Order, OrderItem, Product, ProductVariant, Store, StoreInventory


MAX_REPORT_ROWS = 50
MAX_QUERY_SECONDS = 5

REPORT_FIELDS = {
    Product: (
        'id', 'name', 'sku', 'price', 'mrp', 'brand', 'brand_ref_id',
        'sub_category_id', 'gender', 'is_active', 'featured', 'stock',
        'created_at',
    ),
    ProductVariant: (
        'id', 'product_id', 'sku', 'color_id', 'size_id', 'price', 'mrp',
        'stock', 'is_active',
    ),
    Order: (
        'id', 'order_number', 'total_amount', 'status', 'payment_status',
        'is_backorder', 'assigned_store_id', 'created_at', 'updated_at',
    ),
    OrderItem: (
        'id', 'order_id', 'product_id', 'variant_id', 'quantity', 'price',
        'mrp', 'sku', 'size', 'color',
    ),
    Store: ('id', 'store_id', 'store_code', 'city', 'state', 'is_active'),
    StoreInventory: (
        'id', 'store_id', 'variant_id', 'sku', 'quantity', 'reserved',
        'damaged', 'in_transit', 'min_stock', 'max_stock', 'reorder_level',
    ),
}

ALLOWED_SQL_FUNCTIONS = {
    'abs', 'avg', 'coalesce', 'count', 'date', 'datetime', 'ifnull', 'julianday',
    'length', 'like', 'lower', 'max', 'min', 'nullif', 'round', 'strftime',
    'substr', 'sum', 'time', 'trim', 'upper',
}


class AdminReportError(Exception):
    """A report could not be generated or executed safely."""


def _report_schema():
    lines = []
    allowed_columns = {}
    for model, field_names in REPORT_FIELDS.items():
        table = model._meta.db_table
        model_fields = {
            field.attname: field.column for field in model._meta.fields
        }
        columns = [model_fields[name] for name in field_names]
        allowed_columns[table] = set(columns)
        lines.append(f'{table} ({", ".join(columns)})')
    return '\n'.join(lines), allowed_columns


def _sql_dialect():
    return 'PostgreSQL' if connection.vendor == 'postgresql' else 'SQLite'


def _execute_readonly_report_postgres(query):
    """Run the generated SELECT as a restricted, read-only PostgreSQL role.

    SQLite enforces the column allow-list through an authorizer callback;
    PostgreSQL has no equivalent, so the allow-list is enforced with a role
    that only has column-level SELECT grants (see the ``create_report_role``
    management command). Without that role the feature stays disabled.
    """
    role = getattr(settings, 'REPORT_DB_ROLE', '')
    if not role:
        raise AdminReportError(
            'Admin SQL reports on PostgreSQL need REPORT_DB_ROLE and the '
            'restricted role (run: python manage.py create_report_role).'
        )
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute('SET TRANSACTION READ ONLY')
                cursor.execute('SET LOCAL ROLE ' + connection.ops.quote_name(role))
                cursor.execute('SET LOCAL statement_timeout = %s', [MAX_QUERY_SECONDS * 1000])
                cursor.execute(query)
                columns = [d[0] for d in cursor.description or ()]
                rows = cursor.fetchmany(MAX_REPORT_ROWS + 1)
        return columns, rows[:MAX_REPORT_ROWS], len(rows) > MAX_REPORT_ROWS
    except Exception as error:
        raise AdminReportError('The generated report query could not be executed safely.') from error


def _execute_readonly_report(sql, allowed_columns):
    query = sql.strip()
    if query.endswith(';'):
        query = query[:-1].rstrip()
    if not re.match(r'^(SELECT|WITH)\b', query, flags=re.IGNORECASE):
        raise AdminReportError('The generated report was not a read-only SELECT query.')

    if connection.vendor == 'postgresql':
        return _execute_readonly_report_postgres(query)
    if connection.vendor != 'sqlite':
        raise AdminReportError('Admin SQL reports support only SQLite or PostgreSQL.')

    connection.ensure_connection()
    raw_connection = connection.connection
    deadline = time.monotonic() + MAX_QUERY_SECONDS

    def authorize(action, argument1, argument2, _database_name, _source):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            allowed = allowed_columns.get(argument1)
            if allowed is not None and (not argument2 or argument2 in allowed):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION:
            function_name = (argument2 or argument1 or '').lower()
            return (
                sqlite3.SQLITE_OK
                if function_name in ALLOWED_SQL_FUNCTIONS
                else sqlite3.SQLITE_DENY
            )
        return sqlite3.SQLITE_DENY

    def stop_expensive_query():
        return int(time.monotonic() > deadline)

    raw_connection.set_authorizer(authorize)
    raw_connection.set_progress_handler(stop_expensive_query, 1000)
    try:
        with connection.cursor() as cursor:
            cursor.execute(query)
            columns = [description[0] for description in cursor.description or ()]
            rows = cursor.fetchmany(MAX_REPORT_ROWS + 1)
        return columns, rows[:MAX_REPORT_ROWS], len(rows) > MAX_REPORT_ROWS
    except Exception as error:
        raise AdminReportError('The generated report query could not be executed safely.') from error
    finally:
        raw_connection.set_progress_handler(None, 0)
        raw_connection.set_authorizer(None)


def generate_admin_sql_report(question, llm):
    from langchain_core.output_parsers import StrOutputParser
    from langchain_core.prompts import ChatPromptTemplate

    schema, allowed_columns = _report_schema()
    sql_prompt = ChatPromptTemplate.from_messages([
        (
            'system',
            'You are a business reporting assistant. Convert the administrator question '
            'into exactly one ' + _sql_dialect() + ' SELECT query. Use only the listed tables and columns. '
            'Never select customer names, addresses, phone numbers, credentials, or any '
            'unlisted field. Do not use PRAGMA, subqueries against unlisted tables, or '
            'write operations. Prefer a concise aggregate or report, and include LIMIT 50. '
            'Return only SQL, without markdown or explanation.\n\n'
            'Allowed schema:\n{schema}',
        ),
        ('human', '{question}'),
    ])
    sql = (sql_prompt | llm | StrOutputParser()).invoke({
        'schema': schema,
        'question': question,
    })
    columns, rows, truncated = _execute_readonly_report(sql, allowed_columns)
    if not rows:
        return 'No matching records were found in the store database.'

    data = [
        dict(zip(columns, row))
        for row in rows
    ]
    summary_prompt = ChatPromptTemplate.from_messages([
        (
            'system',
            'You are a business executive reporting assistant. Answer the administrator '
            'using only the supplied SQL result. State relevant totals and trends clearly. '
            'Do not infer facts not present in the result. If the result is empty, say so.',
        ),
        (
            'human',
            'Administrator question: {question}\n'
            'Executed read-only SQL: {sql}\n'
            'Database rows (JSON): {rows}\n'
            'More than {row_limit} rows were returned: {truncated}',
        ),
    ])
    summary = (summary_prompt | llm | StrOutputParser()).invoke({
        'question': question,
        'sql': sql.strip(),
        'rows': json.dumps(data, default=str),
        'row_limit': MAX_REPORT_ROWS,
        'truncated': truncated,
    })
    row_lines = [
        ' | '.join(f'{column}: {value}' for column, value in row.items())
        for row in data
    ]
    report = f'{summary}\n\nReport rows:\n' + '\n'.join(row_lines)
    if truncated:
        report += f'\nShowing the first {MAX_REPORT_ROWS} rows.'
    return report

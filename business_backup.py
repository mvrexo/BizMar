"""Validated Excel backup and atomic restore for the single-owner business DB."""
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
import math
import numbers
import sqlite3
import zipfile

import pandas as pd
import sqlite_db

TABLES = ('products', 'customers', 'orders', 'order_items', 'payments')
MANIFEST_SHEET = '_bizmar_manifest'
NULLS_SHEET = '_bizmar_nulls'
MANIFEST_FORMAT = 'bizmar-business-backup'
MANIFEST_VERSION = 1
MAX_BACKUP_BYTES = 25 * 1024 * 1024


def create_excel_backup(tables):
    """Create the versioned Excel workbook used for business-data restore."""
    missing = set(TABLES) - set(tables)
    if missing:
        raise ValueError(f'The export is missing required tables: {", ".join(sorted(missing))}.')
    sqlite_db.initialize()
    with closing(sqlite_db._connect()) as connection:
        schema = _schema(connection)
    output = BytesIO()
    with pd.ExcelWriter(
        output,
        engine='openpyxl',
    ) as writer:
        pd.DataFrame([{'format': MANIFEST_FORMAT, 'version': MANIFEST_VERSION}]).to_excel(
            writer, sheet_name=MANIFEST_SHEET, index=False
        )
        null_cells = []
        for name in TABLES:
            frame = tables[name]
            if frame.empty and len(frame.columns) == 0:
                frame = pd.DataFrame(columns=list(schema[name]))
            if set(frame.columns) != set(schema[name]):
                raise ValueError(f'The {name} export has incompatible columns.')
            frame = frame.loc[:, list(schema[name])]
            frame.to_excel(writer, sheet_name=name, index=False)
            for row_number, (_, row) in enumerate(frame.iterrows(), start=2):
                for column, value in row.items():
                    if _is_null(value):
                        null_cells.append({
                            'table': name,
                            'excel_row': row_number,
                            'column': column,
                        })
        null_sheet = pd.DataFrame(null_cells, columns=['table', 'excel_row', 'column'])
        null_sheet.to_excel(writer, sheet_name=NULLS_SHEET, index=False)
        writer.sheets[NULLS_SHEET].sheet_state = 'hidden'
        for worksheet in writer.sheets.values():
            for row in worksheet.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str):
                        cell.data_type = 's'
    return output.getvalue()


def _is_null(value):
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _schema(connection):
    schema = {}
    for table in TABLES:
        schema[table] = {
            row['name']: {
                'type': (row['type'] or '').upper(),
                'notnull': bool(row['notnull'] or row['pk']),
            }
            for row in connection.execute(f'PRAGMA table_info("{table}")')
        }
    return schema


def _normalize_cell(value, column, table, excel_row, *, legacy):
    declared_type = column['type']
    affinity = 'INTEGER' if 'INT' in declared_type else (
        'REAL' if any(token in declared_type for token in ('REAL', 'FLOA', 'DOUB')) else (
            'NUMERIC' if any(token in declared_type for token in ('NUMERIC', 'DECIMAL')) else 'TEXT'
        )
    )
    location = f'{table} row {excel_row}'
    if value is None:
        normalized = None
    elif isinstance(value, (pd.Timestamp, datetime, date)):
        if affinity != 'TEXT':
            raise ValueError(f'{location} has a date where a number is required.')
        normalized = value.isoformat(sep=' ') if isinstance(value, (pd.Timestamp, datetime)) else value.isoformat()
    elif isinstance(value, bool):
        normalized = int(value)
    elif affinity == 'INTEGER':
        if isinstance(value, numbers.Real):
            if not math.isfinite(float(value)) or not float(value).is_integer():
                raise ValueError(f'{location} has a non-integer value.')
            normalized = int(value)
        elif isinstance(value, numbers.Integral):
            normalized = int(value)
        elif isinstance(value, str) and value.strip():
            try:
                normalized = int(value.strip())
            except ValueError:
                raise ValueError(f'{location} has a non-integer value.') from None
        else:
            normalized = None
    elif affinity in ('REAL', 'NUMERIC'):
        if isinstance(value, (numbers.Real, Decimal)):
            normalized = float(value)
        elif isinstance(value, str) and value.strip():
            try:
                normalized = float(value.strip())
            except ValueError:
                raise ValueError(f'{location} has a non-numeric value.') from None
        else:
            normalized = None
        if normalized is not None and not math.isfinite(normalized):
            raise ValueError(f'{location} has a non-finite numeric value.')
    else:
        if value == '' and legacy and not column['notnull']:
            normalized = None
        else:
            normalized = str(value)
    if normalized is None and column['notnull']:
        raise ValueError(f'{location} is missing a required value.')
    return normalized


def parse_excel_backup(contents):
    """Validate workbook shape, values, and foreign-key references without writing."""
    if not isinstance(contents, bytes) or not contents:
        raise ValueError('Choose a non-empty BizMar Excel backup.')
    if len(contents) > MAX_BACKUP_BYTES:
        raise ValueError('Excel backup must be 25 MB or smaller.')
    if not zipfile.is_zipfile(BytesIO(contents)):
        raise ValueError('The selected file is not a valid .xlsx workbook.')

    sqlite_db.initialize()
    try:
        workbook = pd.read_excel(
            BytesIO(contents),
            sheet_name=None,
            dtype=object,
            keep_default_na=False,
            engine='openpyxl',
        )
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        raise ValueError('The selected file could not be read as a BizMar Excel backup.') from error

    expected_sheets = set(TABLES) | {MANIFEST_SHEET, NULLS_SHEET}
    actual_sheets = set(workbook)
    if not set(TABLES).issubset(actual_sheets):
        raise ValueError('Backup must contain products, customers, orders, order_items, and payments sheets.')
    if actual_sheets - expected_sheets:
        raise ValueError('Backup contains unsupported worksheets.')
    versioned = MANIFEST_SHEET in workbook
    if versioned:
        manifest = workbook[MANIFEST_SHEET]
        if (list(manifest.columns) != ['format', 'version'] or len(manifest) != 1
                or manifest.iloc[0]['format'] != MANIFEST_FORMAT
                or str(manifest.iloc[0]['version']) != str(MANIFEST_VERSION)):
            raise ValueError('The BizMar backup format or version is not supported.')
        if NULLS_SHEET not in workbook:
            raise ValueError('The BizMar backup is missing its null-value metadata.')
    elif NULLS_SHEET in workbook:
        raise ValueError('The workbook contains unsupported backup metadata.')

    null_cells = {table: set() for table in TABLES}
    if versioned:
        null_frame = workbook[NULLS_SHEET]
        if list(null_frame.columns) != ['table', 'excel_row', 'column']:
            raise ValueError('The backup null-value metadata is invalid.')
        for _, null_cell in null_frame.iterrows():
            table = null_cell['table']
            column = null_cell['column']
            excel_row = null_cell['excel_row']
            if (table not in TABLES or not isinstance(excel_row, numbers.Real)
                    or not float(excel_row).is_integer() or column == ''):
                raise ValueError('The backup null-value metadata is invalid.')
            coordinate = (int(excel_row), column)
            if coordinate in null_cells[table]:
                raise ValueError('The backup null-value metadata contains duplicates.')
            null_cells[table].add(coordinate)

    with closing(sqlite_db._connect()) as connection:
        schema = _schema(connection)

    parsed = {}
    for table in TABLES:
        frame = workbook[table]
        if not frame.columns.is_unique:
            raise ValueError(f'The {table} sheet contains duplicate column names.')
        expected_columns = list(schema[table])
        actual_columns = list(frame.columns)
        if set(actual_columns) != set(expected_columns):
            missing = sorted(set(expected_columns) - set(actual_columns))
            extra = sorted(set(actual_columns) - set(expected_columns))
            details = []
            if missing:
                details.append('missing: ' + ', '.join(missing))
            if extra:
                details.append('unexpected: ' + ', '.join(extra))
            raise ValueError(f'The {table} sheet has incompatible columns ({"; ".join(details)}).')

        frame = frame.loc[~frame.apply(lambda row: all(value == '' for value in row), axis=1)]
        records = []
        seen_ids = set()
        null_columns_by_row = {}
        available_rows = {index + 2 for index in frame.index}
        for row_number, column in null_cells[table]:
            if row_number not in available_rows or column not in expected_columns:
                raise ValueError('The backup null-value metadata does not match its data.')
            null_columns_by_row.setdefault(row_number, set()).add(column)
        for index, row in frame.iterrows():
            excel_row = index + 2
            empty_columns = null_columns_by_row.get(excel_row, ())
            if any(row[column] != '' for column in empty_columns):
                raise ValueError('The backup null-value metadata does not match its data.')
            record = {
                name: _normalize_cell(
                    None if name in empty_columns else row[name],
                    schema[table][name],
                    table,
                    excel_row,
                    legacy=not versioned,
                )
                for name in expected_columns
            }
            identity = record['id']
            if identity is None or identity <= 0:
                raise ValueError(f'{table} row {excel_row} must have a positive ID.')
            if identity in seen_ids:
                raise ValueError(f'The {table} sheet contains duplicate IDs.')
            seen_ids.add(identity)
            records.append(record)
        parsed[table] = records

    product_ids = {row['id'] for row in parsed['products']}
    customer_ids = {row['id'] for row in parsed['customers']}
    order_ids = {row['id'] for row in parsed['orders']}
    for row in parsed['orders']:
        if row['customer_id'] not in customer_ids:
            raise ValueError('An order refers to a customer that is not in the backup.')
    for row in parsed['order_items']:
        if row['order_id'] not in order_ids:
            raise ValueError('An order item refers to an order that is not in the backup.')
        if row['product_id'] is not None and row['product_id'] not in product_ids:
            raise ValueError('An order item refers to a product that is not in the backup.')
    for row in parsed['payments']:
        if row['order_id'] not in order_ids:
            raise ValueError('A payment refers to an order that is not in the backup.')
    return parsed


def _nonempty_tables(connection):
    tables = {
        row['name'] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    protected = set(TABLES)
    if 'order_requests' in tables:
        protected.add('order_requests')
    while True:
        dependent = set()
        for table in tables - protected:
            foreign_keys = connection.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()
            if any(row['table'] in protected for row in foreign_keys):
                dependent.add(table)
        if not dependent:
            break
        protected.update(dependent)
    nonempty = []
    for table in sorted(protected):
        if table in tables and connection.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
            nonempty.append(table)
    return tuple(nonempty)


def nonempty_business_tables():
    """Return populated business tables and records that depend on them."""
    sqlite_db.initialize()
    with closing(sqlite_db._connect()) as connection:
        return _nonempty_tables(connection)


def restore_excel_backup(contents):
    """Restore a validated workbook atomically, only into an empty business DB."""
    records = parse_excel_backup(contents)
    try:
        with sqlite_db.transaction() as connection:
            nonempty = _nonempty_tables(connection)
            if nonempty:
                raise ValueError(
                    'Restore is allowed only when business tables and related records are empty.'
                )
            for table in TABLES:
                rows = records[table]
                if not rows:
                    continue
                columns = list(rows[0])
                quoted_columns = ', '.join(f'"{column}"' for column in columns)
                placeholders = ', '.join('?' for _ in columns)
                connection.executemany(
                    f'INSERT INTO "{table}" ({quoted_columns}) VALUES ({placeholders})',
                    [tuple(row[column] for column in columns) for row in rows],
                )
            if connection.execute('PRAGMA foreign_key_check').fetchone():
                raise ValueError('Backup relationships failed database validation.')
    except sqlite3.IntegrityError as error:
        raise ValueError(
            'Restore was rolled back because one or more records violate database constraints.'
        ) from error
    return {table: len(records[table]) for table in TABLES}

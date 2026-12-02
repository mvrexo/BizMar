"""BizMar Excel backup tests use isolated SQLite databases only."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

import business_backup
import sqlite_db


class BusinessBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / 'source.sqlite3'
        self.db_path_patch = patch.object(sqlite_db, 'DB_PATH', self.database)
        self.initialized_patch = patch.object(sqlite_db, '_INITIALIZED_PATH', None)
        self.db_path_patch.start()
        self.initialized_patch.start()
        self.addCleanup(self.db_path_patch.stop)
        self.addCleanup(self.initialized_patch.stop)
        sqlite_db.initialize()

    def _seed_business_records(self):
        with sqlite_db.transaction() as connection:
            connection.execute(
                "INSERT INTO products(id, name, category, price, unit_cost) VALUES (11, 'Cake', 'Dessert', 12.5, 5.25)"
            )
            connection.execute(
                """INSERT INTO customers(
                       id, customer_id, full_name, name, phone, phone_number,
                       normalized_phone, address, state, notes, archived
                   ) VALUES (21, 'C021', 'Owner Customer', 'Owner Customer',
                             '0123456789', '0123456789', '+60123456789',
                             'Home', 'Kelantan', 'Keep this note', 0)"""
            )
            connection.execute(
                """INSERT INTO orders(
                       id, order_code, customer_id, due_date, fulfilment_date,
                       total_amount, status, payment_status, notes
                   ) VALUES (31, 'BM031', 21, '2026-10-25', '2026-10-25',
                             25.0, 'Completed', 'Partial', 'Order note')"""
            )
            connection.execute(
                """INSERT INTO order_items(
                       id, order_id, product_id, product_name, quantity,
                       unit_price, unit_cost, subtotal
                   ) VALUES (41, 31, 11, 'Cake snapshot', 2, 12.5, 5.25, 25.0)"""
            )
            connection.execute(
                """INSERT INTO payments(id, order_id, amount, method, reference)
                   VALUES (51, 31, 10.0, 'Transfer', 'REF-51')"""
            )

    def _export_bytes(self):
        tables = {
            table: pd.DataFrame(sqlite_db.all_rows(table))
            for table in business_backup.TABLES
        }
        return business_backup.create_excel_backup(tables)

    def test_round_trip_preserves_all_five_business_tables(self):
        self._seed_business_records()
        expected = {
            table: sqlite_db.all_rows(table)
            for table in business_backup.TABLES
        }
        workbook = self._export_bytes()
        restored_database = Path(self.temp.name) / 'restored.sqlite3'

        with patch.object(sqlite_db, 'DB_PATH', restored_database), \
                patch.object(sqlite_db, '_INITIALIZED_PATH', None):
            sqlite_db.initialize()
            counts = business_backup.restore_excel_backup(workbook)
            actual = {
                table: sqlite_db.all_rows(table)
                for table in business_backup.TABLES
            }

        self.assertEqual(counts, {
            'products': 1, 'customers': 1, 'orders': 1,
            'order_items': 1, 'payments': 1,
        })
        self.assertEqual(actual, expected)

    def test_invalid_foreign_key_is_rejected_during_preview(self):
        self._seed_business_records()
        before = {
            table: sqlite_db.all_rows(table)
            for table in business_backup.TABLES
        }
        tables = {
            table: pd.DataFrame(sqlite_db.all_rows(table))
            for table in business_backup.TABLES
        }
        tables['orders'].loc[0, 'customer_id'] = 999

        with self.assertRaisesRegex(ValueError, 'customer'):
            business_backup.parse_excel_backup(business_backup.create_excel_backup(tables))
        self.assertEqual({
            table: sqlite_db.all_rows(table)
            for table in business_backup.TABLES
        }, before)

    def test_nonempty_target_is_never_overwritten(self):
        self._seed_business_records()
        workbook = self._export_bytes()
        before = sqlite_db.all_rows('products')

        with self.assertRaisesRegex(ValueError, 'empty'):
            business_backup.restore_excel_backup(workbook)

        self.assertEqual(sqlite_db.all_rows('products'), before)
        self.assertEqual(len(sqlite_db.all_rows('customers')), 1)

    def test_constraint_failure_rolls_back_every_table(self):
        self._seed_business_records()
        tables = {
            table: pd.DataFrame(sqlite_db.all_rows(table))
            for table in business_backup.TABLES
        }
        duplicate = tables['orders'].iloc[0].copy()
        duplicate['id'] = 32
        tables['orders'] = pd.concat(
            [tables['orders'], duplicate.to_frame().T],
            ignore_index=True,
        )
        workbook = business_backup.create_excel_backup(tables)
        restored_database = Path(self.temp.name) / 'rollback.sqlite3'

        with patch.object(sqlite_db, 'DB_PATH', restored_database), \
                patch.object(sqlite_db, '_INITIALIZED_PATH', None):
            sqlite_db.initialize()
            with self.assertRaisesRegex(ValueError, 'rolled back'):
                business_backup.restore_excel_backup(workbook)
            self.assertTrue(all(not sqlite_db.all_rows(table) for table in business_backup.TABLES))

    def test_formula_like_business_text_is_exported_as_literal_text(self):
        self._seed_business_records()
        tables = {
            table: pd.DataFrame(sqlite_db.all_rows(table))
            for table in business_backup.TABLES
        }
        tables['products'].loc[0, 'name'] = '=HYPERLINK("https://example.invalid")'

        parsed = business_backup.parse_excel_backup(
            business_backup.create_excel_backup(tables)
        )

        self.assertEqual(
            parsed['products'][0]['name'],
            '=HYPERLINK("https://example.invalid")',
        )

    def test_empty_tables_export_with_schema_headers_and_restore(self):
        workbook = business_backup.create_excel_backup({
            table: pd.DataFrame(sqlite_db.all_rows(table))
            for table in business_backup.TABLES
        })

        parsed = business_backup.parse_excel_backup(workbook)
        self.assertEqual(
            {table: len(rows) for table, rows in parsed.items()},
            {table: 0 for table in business_backup.TABLES},
        )

    def test_missing_required_sheet_is_rejected(self):
        from io import BytesIO
        invalid = BytesIO()
        with pd.ExcelWriter(invalid, engine='openpyxl') as writer:
            pd.DataFrame({'id': [1]}).to_excel(writer, sheet_name='products', index=False)
        with self.assertRaisesRegex(ValueError, 'must contain'):
            business_backup.parse_excel_backup(invalid.getvalue())


if __name__ == '__main__':
    unittest.main()

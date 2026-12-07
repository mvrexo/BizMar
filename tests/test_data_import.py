import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import data_import
import sqlite_db


class DataImportStateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.database_path = patch.object(
            sqlite_db, 'DB_PATH', Path(self.temporary.name) / 'data_import.sqlite3'
        )
        self.initialized_path = patch.object(sqlite_db, '_INITIALIZED_PATH', None)
        self.database_path.start()
        self.initialized_path.start()
        sqlite_db.initialize()

    def tearDown(self):
        self.initialized_path.stop()
        self.database_path.stop()
        self.temporary.cleanup()

    def _customer(self, name, phone, state=''):
        return sqlite_db.add('customers', {
            'name': name,
            'phone': phone,
            'address': 'Sample address',
            'state': state,
        })

    def _order(self, customer):
        return sqlite_db.add('orders', {
            'customer_id': customer['id'],
            'ordered_at': '2026-06-01T12:00:00+08:00',
            'due_date': '2026-06-03',
            'fulfilment_date': '2026-06-03',
            'fulfilment_method': 'Pickup',
            'status': 'Completed',
        })

    def test_master_import_saves_customer_state_and_order_snapshot(self):
        row = {
            'Order Reference': 'SAMPLE-001',
            'Order Date': '2026-06-01',
            'Due Date': '2026-06-03',
            'Customer Name': 'Sample Customer',
            'Customer Phone': '010-0000-0001',
            'Customer Address': 'Johor Bahru, Johor',
            'Customer State': 'Johor',
            'Product Name': 'Tart Nenas (30 pieces / jar)',
            'Category': 'Kuih Raya',
            'Selling Price': '32.00',
            'Unit Cost': '10.00',
            'Availability': 'Available',
            'Quantity': '1',
            'Unit Price': '32.00',
            'Status': 'Completed',
            'Amount Paid': '32.00',
            'Payment Method': 'Transfer',
        }
        legacy_row = row.copy()
        del legacy_row['Customer State']
        self.assertEqual(data_import._master_validate(pd.DataFrame([legacy_row]), {
            'customers': [], 'products': [], 'orders': [],
        }), [])

        result = data_import._master_insert(pd.DataFrame([row]))

        customer = sqlite_db.all_rows('customers')[0]
        order = sqlite_db.all_rows('orders')[0]
        self.assertEqual(customer['state'], 'Johor')
        self.assertEqual(order['customer_state_snapshot'], 'Johor')
        self.assertEqual(result['customers'], 1)
        self.assertEqual(result['customer_states_updated'], 0)

    def test_customer_state_import_fills_customers_and_blank_order_snapshots(self):
        blank_customer = self._customer('Sample Customer 01', '01000000001')
        known_customer = self._customer('Sample Customer 02', '01000000002', state='Kedah')
        blank_order = self._order(blank_customer)
        known_order = self._order(known_customer)
        state_rows = pd.DataFrame([
            {'Customer Phone': '010-0000-0001', 'Customer State': 'Johor'},
            {'Customer Phone': '010-0000-0002', 'Customer State': 'Kedah'},
        ])

        self.assertEqual(data_import._customer_state_validate(
            state_rows, sqlite_db.all_rows('customers')
        ), [])
        result = data_import._customer_state_import(state_rows)

        customers = {row['id']: row for row in sqlite_db.all_rows('customers')}
        orders = {row['id']: row for row in sqlite_db.all_rows('orders')}
        self.assertEqual(customers[blank_customer['id']]['state'], 'Johor')
        self.assertEqual(customers[known_customer['id']]['state'], 'Kedah')
        self.assertEqual(orders[blank_order['id']]['customer_state_snapshot'], 'Johor')
        self.assertEqual(orders[known_order['id']]['customer_state_snapshot'], 'Kedah')
        self.assertEqual(result, {'customers_updated': 1, 'order_snapshots_updated': 1})

    def test_customer_state_import_rejects_unknown_or_conflicting_states(self):
        customer = self._customer('Sample Customer', '01000000001', state='Kedah')
        invalid_rows = pd.DataFrame([
            {'Customer Phone': '010-0000-0001', 'Customer State': 'Atlantis'},
        ])
        conflicting_rows = pd.DataFrame([
            {'Customer Phone': '010-0000-0001', 'Customer State': 'Johor'},
        ])

        self.assertTrue(data_import._customer_state_validate(
            invalid_rows, sqlite_db.all_rows('customers')
        ))
        self.assertTrue(data_import._customer_state_validate(
            conflicting_rows, sqlite_db.all_rows('customers')
        ))
        with self.assertRaises(ValueError):
            data_import._customer_state_import(invalid_rows)
        self.assertEqual(sqlite_db.all_rows('customers')[0]['state'], 'Kedah')
        self.assertEqual(customer['state'], 'Kedah')

    def test_master_import_fills_existing_customer_state_and_accepts_blank_duplicate_row(self):
        customer = self._customer('Sample Customer', '01000000001')
        base_row = {
            'Order Reference': 'SAMPLE-002',
            'Order Date': '2026-06-01',
            'Due Date': '2026-06-03',
            'Customer Name': 'Sample Customer',
            'Customer Phone': '010-0000-0001',
            'Customer Address': 'Johor Bahru, Johor',
            'Product Name': 'Tart Nenas',
            'Category': 'Kuih Raya',
            'Selling Price': '32.00',
            'Unit Cost': '10.00',
            'Availability': 'Available',
            'Quantity': '1',
            'Unit Price': '32.00',
            'Status': 'Completed',
            'Amount Paid': '32.00',
            'Payment Method': 'Transfer',
        }
        filled_row = dict(base_row, **{
            'Customer State': 'Johor',
            'Product Name': 'Almond London',
        })
        blank_row = dict(base_row)
        frame = pd.DataFrame([filled_row, blank_row])

        self.assertEqual(data_import._master_validate(frame, {
            'customers': sqlite_db.all_rows('customers'),
            'products': sqlite_db.all_rows('products'),
            'orders': sqlite_db.all_rows('orders'),
        }), [])
        result = data_import._master_insert(frame)

        saved_customer = sqlite_db.all_rows('customers')[0]
        saved_order = sqlite_db.all_rows('orders')[0]
        self.assertEqual(saved_customer['state'], 'Johor')
        self.assertEqual(saved_order['customer_state_snapshot'], 'Johor')
        self.assertEqual(result['customer_states_updated'], 1)


if __name__ == '__main__':
    unittest.main()

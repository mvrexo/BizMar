"""Email-only access and logout checks using synthetic sessions and SDK mocks."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest
import auth
import orders_store
from test_auth import SessionState, verified_user

ROOT = Path(__file__).resolve().parents[1]


class EmailPasswordOnlyTests(unittest.TestCase):
    def app_gate(self, token=False):
        source = (ROOT / 'app.py').read_text(encoding='utf-8')
        source = source[:source.index('st.session_state.authenticated = True')]
        initial = "import streamlit as st\nst.session_state.authenticated=True\nst.session_state.local_owner_email='intruder@example.test'\n"
        if token:
            initial += "st.session_state.supabase_access_token='synthetic-token'\n"
        source = initial + source + "\nst.success('Protected boundary reached')\n"
        endpoint = 'https://' + 't' * 20 + '.supabase.co'
        settings = {'SUPABASE_URL': endpoint, 'SUPABASE_ANON_KEY': 'synthetic-key',
                    'OWNER_EMAIL': 'owner@example.test',
                    'BIZMAR_AUTH_DEPLOYMENT': {'mode': 'production', 'approved_supabase_url': endpoint}}
        client = Mock()
        client.auth.get_user.return_value = SimpleNamespace(user=verified_user())
        with patch('streamlit.secrets', settings), patch('sqlite_db.configured', return_value=True), patch(
            'supabase.create_client', return_value=client
        ):
            app = AppTest.from_string(source).run(timeout=60)
        self.assertFalse(app.exception, [str(error.value) for error in app.exception])
        return app, client

    def test_stale_authenticated_flag_and_local_identity_cannot_access_dashboard(self):
        app, client = self.app_gate()
        self.assertFalse(app.session_state['authenticated'])
        self.assertEqual(len(app.success), 0)
        self.assertTrue(any(button.key == 'login_submit' for button in app.button))
        client.auth.get_user.assert_not_called()

    def test_verified_supabase_owner_can_cross_protected_boundary(self):
        app, client = self.app_gate(token=True)
        self.assertEqual([item.value for item in app.success], ['Protected boundary reached'])
        with self.assertRaises(KeyError):
            app.session_state['local_owner_email']
        client.auth.get_user.assert_called_once_with('synthetic-token')

    def test_orders_reject_legacy_identity_without_supabase_authorization(self):
        with patch.object(orders_store, 'profile_identity', return_value='owner@example.test'), patch(
            'streamlit.session_state', {'local_owner_email': 'owner@example.test', 'authenticated': True}
        ), patch.object(auth, 'is_authorized_supabase_user', return_value=False):
            with self.assertRaises(PermissionError):
                orders_store.current_owner()

    def test_orders_accept_verified_supabase_owner(self):
        with patch.object(orders_store, 'profile_identity', return_value='owner@example.test'), patch.object(
            auth, 'is_authorized_supabase_user', return_value=True
        ) as authorized:
            self.assertEqual(orders_store.current_owner(), 'owner@example.test')
        authorized.assert_called_once_with()

    def test_logout_clears_session_even_when_revoke_fails(self):
        session = SessionState(supabase_access_token='synthetic-token', supabase_refresh_token='synthetic-refresh',
                               authenticated=True, local_owner_email='old-local@example.test')
        with patch.object(auth.st, 'session_state', session), patch.object(
            auth, 'get_auth_client', side_effect=auth.UATBlocked('synthetic policy failure')
        ):
            auth.sign_out_email()
        self.assertEqual(session, {'authenticated': False})

    def test_no_oauth_modules_routes_or_native_google_identity_remain(self):
        for name in ('auth_flow_state.py',):
            self.assertFalse((ROOT / name).exists())
        for path in ROOT.glob('*.py'):
            tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'st':
                    self.assertNotIn(node.attr, {'login', 'logout', 'user'}, str(path))
                if isinstance(node, ast.FunctionDef):
                    self.assertNotIn(node.name, {'create_google_oauth_url', 'complete_google_oauth_callback',
                                                'google_oauth_configured', 'is_authorized_google_user'}, str(path))
        login = (ROOT / 'login_ui.py').read_text(encoding='utf-8')
        self.assertNotIn('google', login.lower())
        self.assertNotIn('Authlib', (ROOT / 'requirements.txt').read_text())

    def test_both_logout_controls_use_supabase_logout_and_rerun(self):
        for filename, key, callback in (('app.py', 'sidebar_signout', 'sign_out_email'),
                                        ('settings_ui.py', 'settings_secure_logout', 'sign_out')):
            tree = ast.parse((ROOT / filename).read_text(encoding='utf-8'))
            handler = next(node for node in ast.walk(tree) if isinstance(node, ast.If)
                           and isinstance(node.test, ast.Call)
                           and any(item.arg == 'key' and isinstance(item.value, ast.Constant)
                                   and item.value.value == key for item in node.test.keywords))
            self.assertIsInstance(handler.body[0].value.func, ast.Name)
            self.assertEqual(handler.body[0].value.func.id, callback)
            self.assertEqual(handler.body[1].value.func.attr, 'rerun')


if __name__ == '__main__':
    unittest.main()

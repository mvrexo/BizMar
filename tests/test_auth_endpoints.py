import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import uat_hardening as guard
import auth

class AuthEndpointTests(unittest.TestCase):
    endpoint = 'https://' + 't' * 20 + '.supabase.co'

    def production(self):
        return {'mode': 'production', 'approved_supabase_url': self.endpoint}

    def test_explicit_approved_endpoint_only(self):
        with patch.object(Path, 'read_text', side_effect=AssertionError('Local policy read')):
            guard.check_endpoint(self.endpoint, deployment_config=self.production())
        with self.assertRaises(guard.UATBlocked):
            guard.check_endpoint('https://' + 'x' * 20 + '.supabase.co', deployment_config=self.production())

    def test_spoofed_cloud_origin_cannot_bypass_missing_configuration(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(guard, 'ROOT', Path(directory)):
            for origin in (None, 'https://bizmar.streamlit.app/', 'http://localhost:8501/'):
                with self.subTest(origin=origin), self.assertRaises(guard.UATBlocked):
                    guard.check_endpoint(self.endpoint, deployment_origin=origin)

    def test_missing_malformed_and_unknown_configuration_is_denied(self):
        configurations = (None, {}, 'production', {'mode': 'cloud'}, {'mode': 'production'}, {'mode': 'production', 'approved_supabase_url': '*'}, {'mode': 'production', 'approved_supabase_url': self.endpoint + '/'}, {'mode': 'local-uat', 'approved_supabase_url': self.endpoint}, {**self.production(), 'skip_validation': True})
        with tempfile.TemporaryDirectory() as directory, patch.object(guard, 'ROOT', Path(directory)):
            for configuration in configurations:
                with self.subTest(configuration=configuration), self.assertRaises(guard.UATBlocked):
                    guard.check_endpoint(self.endpoint, deployment_config=configuration)

    def test_arbitrary_environment_values_never_enable_cloud_exception(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(guard, 'ROOT', Path(directory)), patch.dict(os.environ, {'BIZMAR_DEPLOYMENT': 'production', 'BIZMAR_AUTH_DEPLOYMENT': 'production', 'STREAMLIT_CLOUD': 'true'}), self.assertRaises(guard.UATBlocked):
            guard.check_endpoint(self.endpoint, deployment_origin='https://bizmar.streamlit.app/')

    def test_invalid_endpoints_rejected_even_with_production_configuration(self):
        for endpoint in (None, 123, 'http://' + 't' * 20 + '.supabase.co', 'https://attacker.invalid', self.endpoint + '/auth/v1', self.endpoint + '?redirect=bad', self.endpoint + '#fragment', self.endpoint.replace('https://', 'https://user@'), self.endpoint + ':443', 'https://[invalid'):
            with self.subTest(endpoint=endpoint), self.assertRaises(guard.UATBlocked):
                guard.check_endpoint(endpoint, deployment_config=self.production())

    def test_local_configuration_keeps_allowlist_and_production_denial(self):
        policy = {'dedicated_test_project_ref': 't' * 20, 'production_project_refs': ['p' * 20]}
        with tempfile.TemporaryDirectory() as directory, patch.object(guard, 'ROOT', Path(directory)):
            with self.assertRaises(guard.UATBlocked):
                guard.check_endpoint(self.endpoint, deployment_config={'mode': 'local-uat'})
            path = Path(directory) / 'uat'
            path.mkdir()
            (path / 'endpoint-policy.json').write_text(json.dumps(policy), encoding='utf-8')
            guard.check_endpoint(self.endpoint, deployment_config={'mode': 'local-uat'})
            for project in ('p', 'x'):
                with self.subTest(project=project), self.assertRaises(guard.UATBlocked):
                    guard.check_endpoint('https://' + project * 20 + '.supabase.co', deployment_config={'mode': 'local-uat'})

    def test_invalid_local_policy_shapes_fail_closed(self):
        for policy in (None, [], 'invalid', {}, {'dedicated_test_project_ref': 't' * 20, 'production_project_refs': []}):
            with self.subTest(policy=policy), self.assertRaises(guard.UATBlocked):
                guard.validate_endpoint(self.endpoint, policy)

    def test_auth_client_rejects_missing_server_configuration_before_sdk_creation(self):
        settings = {'SUPABASE_URL': self.endpoint, 'SUPABASE_ANON_KEY': 'synthetic'}
        with patch.object(auth.st, 'secrets', settings), patch.object(auth, 'create_client') as create:
            with self.assertRaises(guard.UATBlocked):
                auth.get_auth_client()
        create.assert_not_called()

    def test_auth_client_uses_server_configuration_without_frontend_context(self):
        settings = {'SUPABASE_URL': self.endpoint, 'SUPABASE_ANON_KEY': 'synthetic',
                    'BIZMAR_AUTH_DEPLOYMENT': self.production()}
        class UntrustedContext:
            @property
            def url(self):
                raise AssertionError('Frontend URL must not be read')
        with patch.object(auth.st, 'secrets', settings), patch.object(auth.st, 'context', UntrustedContext()), patch.object(auth, 'create_client') as create:
            self.assertIs(auth.get_auth_client(), create.return_value)
        create.assert_called_once_with(self.endpoint, 'synthetic')

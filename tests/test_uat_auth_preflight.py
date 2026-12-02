# Offline UAT authentication preflight tests. All values are synthetic.
import copy
import importlib.util
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import uat_auth_preflight as pre
import uat_launch

def fixture():
 secrets=dict(SUPABASE_URL='https://'+'t'*20+'.supabase.co', SUPABASE_ANON_KEY='sb_publishable_'+'a'*40,
              OWNER_EMAIL='owner@uat.invalid', ADMIN_PASSWORD='b'*32, BIZMAR_AUTH_DEPLOYMENT={'mode':'local-uat'})
 approval=dict(environment='dedicated-uat', owner_attests_no_production_data_access=True,
               approved_supabase_url=secrets['SUPABASE_URL'])
 return secrets,approval

class AuthConfigurationTests(unittest.TestCase):
 def test_valid_email_password_configuration(self):
  result=pre.validate_configuration(*fixture())
  self.assertEqual(result['authentication'],'email/password')
  self.assertFalse(result['live_authentication_tested'])
 def test_every_required_setting_is_enforced(self):
  for key in fixture()[0]:
   secrets,approval=fixture(); del secrets[key]
   with self.subTest(key=key),self.assertRaises(pre.PreflightError):pre.validate_configuration(secrets,approval)
 def test_invalid_shape_rejected(self):
  for secrets,approval in (([],{}),({},[])):
   with self.assertRaises(pre.PreflightError):pre.validate_configuration(secrets,approval)
 def test_unapproved_endpoint_rejected(self):
  secrets,approval=fixture(); secrets['SUPABASE_URL']='https://'+'p'*20+'.supabase.co'
  with self.assertRaises(pre.PreflightError):pre.validate_configuration(secrets,approval)
 def test_approval_and_isolation_attestation_remain_required(self):
  for key in fixture()[1]:
   secrets,approval=fixture();del approval[key]
   with self.subTest(key=key),self.assertRaises(pre.PreflightError):pre.validate_configuration(secrets,approval)
 def test_native_auth_and_privileged_keys_rejected(self):
  for key in ('auth','SUPABASE_SERVICE_ROLE_KEY','SUPABASE_SECRET_KEY'):
   secrets,approval=fixture();secrets[key]={'client_secret':'synthetic'} if key=='auth' else 'synthetic'
   with self.subTest(key=key),self.assertRaises(pre.PreflightError):pre.validate_configuration(secrets,approval)
 def test_uat_cannot_select_production_mode(self):
  secrets,approval=fixture(); secrets['BIZMAR_AUTH_DEPLOYMENT']={'mode':'production','approved_supabase_url':secrets['SUPABASE_URL']}
  with self.assertRaises(pre.PreflightError):pre.validate_configuration(secrets,approval)
 def test_admin_strength_and_placeholders_still_checked(self):
  for value in ('short','REPLACE_SEPARATE_DEVELOPMENT_ADMIN_PASSWORD'):
   secrets,approval=fixture();secrets['ADMIN_PASSWORD']=value
   with self.assertRaises(pre.PreflightError):pre.validate_configuration(secrets,approval)
 def test_key_must_be_anon_and_bound_to_approved_project(self):
  import base64
  for role,ref in (('service_role','t'*20),('anon','p'*20)):
   secrets,approval=fixture()
   payload=base64.urlsafe_b64encode(json.dumps(dict(role=role,ref=ref)).encode()).decode().rstrip('=')
   secrets['SUPABASE_ANON_KEY']='synthetic.'+payload+'.signature'
   with self.assertRaises(pre.PreflightError):pre.validate_configuration(secrets,approval)
 def test_errors_and_results_do_not_echo_credentials(self):
  secrets,approval=fixture();result=json.dumps(pre.validate_configuration(secrets,approval))
  for key in ('SUPABASE_ANON_KEY','OWNER_EMAIL','ADMIN_PASSWORD'):self.assertNotIn(secrets[key],result)
  sentinel='private-value';secrets['SUPABASE_URL']=sentinel
  with self.assertRaises(pre.PreflightError) as error:pre.validate_configuration(secrets,approval)
  self.assertNotIn(sentinel,str(error.exception))
 def test_validation_does_not_use_network_or_start_server(self):
  with patch.object(socket,'create_connection',side_effect=AssertionError('Network forbidden')),patch.object(socket.socket,'connect',side_effect=AssertionError('Network forbidden')),patch.object(uat_launch.runpy,'run_path',side_effect=AssertionError('Server forbidden')):
   self.assertEqual(pre.validate_configuration(*fixture())['status'],'passed')

class LauncherTests(unittest.TestCase):
 def setUp(self):
  # Test launcher delegation in its intended venv without starting a process.
  prefix=patch.object(sys,'prefix',str(ROOT/'.venv'));prefix.start();self.addCleanup(prefix.stop)
 def test_check_only_wrapper_never_starts_streamlit(self):
  with patch.object(uat_launch,'preflight',return_value={'status':'passed'}),patch.object(uat_launch.runpy,'run_path',side_effect=AssertionError('Server forbidden')):
   self.assertEqual(uat_launch.main([]),0)
 def test_failed_preflight_cannot_delegate_to_launcher(self):
  with patch.object(uat_launch,'preflight',side_effect=pre.PreflightError('Synthetic missing configuration')),patch.object(uat_launch.runpy,'run_path',side_effect=AssertionError('Server forbidden')):
   self.assertEqual(uat_launch.main(['--launch']),1)
 def test_runtime_configuration_shape_keys(self):
  source=(ROOT/'uat_launch.py').read_text()
  self.assertIn("config.set_option('secrets.files',[str(root/'.streamlit/secrets.toml')])",source)
  self.assertIn("runpy.run_path(str(root.parent/'launch_dev.py'),run_name='__main__')",source)

 def test_approved_launch_delegates_only_to_original_guard_mock(self):
  with patch.object(uat_launch,'preflight',return_value={'status':'passed'}),patch('streamlit.config.set_option') as configure,patch('streamlit.config.on_config_parsed') as parsed,patch.object(uat_launch.runpy,'run_path',return_value={}) as delegate,patch.object(socket.socket,'connect',side_effect=AssertionError('Network forbidden')):
   self.assertEqual(uat_launch.main(['--launch']),0)
   delegate.assert_called_once_with(str(ROOT.parent/'launch_dev.py'),run_name='__main__')
   self.assertTrue(parsed.call_args.kwargs['force_connect'])
   configure.reset_mock();parsed.call_args.args[0]()
   self.assertIn(unittest.mock.call('secrets.files',[str(ROOT/'.streamlit/secrets.toml')]),configure.call_args_list)
   self.assertIn(unittest.mock.call('server.address','127.0.0.1'),configure.call_args_list)


class PrivatePathTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)/'NourSweet';self.root.mkdir()
  path=self.root/'uat_auth_preflight.py';path.write_bytes((ROOT/'uat_auth_preflight.py').read_bytes())
  spec=importlib.util.spec_from_file_location('synthetic_preflight',path);self.module=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.module)
 def tearDown(self):self.temp.cleanup()
 def test_missing_files_do_not_fall_back_or_create_files(self):
  with self.assertRaises(self.module.PreflightError):self.module.preflight()
  self.assertFalse((self.root/'.streamlit').exists())
 def test_wrong_source_directory_rejected(self):
  with self.assertRaisesRegex(self.module.PreflightError,'own isolated'):self.module.preflight(ROOT)
 def test_invalid_toml_redacted(self):
  private=self.root/'.streamlit';private.mkdir()
  (private/'secrets.toml').write_text('password = "SYNTHETIC_UNCLOSED')
  (private/'uat-approval.toml').write_text('environment="dedicated-uat"')
  original=self.root.parent/'original.sqlite3';original.write_bytes(b'synthetic original')
  database=self.root/'nour_sweets.sqlite3';database.write_bytes(b'synthetic dev')
  (self.root.parent/'isolation.json').write_text(json.dumps(dict(workspace=str(self.root),database=str(database),production_database=str(original),development_localappdata=str(self.root.parent/'localappdata'))))
  try:self.module.preflight()
  except self.module.PreflightError as error:self.assertNotIn('SYNTHETIC_UNCLOSED',str(error))
  else:self.fail('Expected parsing rejection')
 def test_private_templates_are_not_runtime_credentials(self):
  private=self.root/'.streamlit';private.mkdir()
  (private/'secrets.toml.example').write_text('placeholder')
  (private/'uat-approval.toml.example').write_text('placeholder')
  with self.assertRaises(self.module.PreflightError):self.module.preflight()

 def test_linked_private_directory_rejected_before_read(self):
  with patch.object(Path,'is_symlink',return_value=True):
   with self.assertRaisesRegex(self.module.PreflightError,'symbolic links'):self.module.preflight()
 def test_database_outside_development_tree_rejected(self):
  private=self.root/'.streamlit';private.mkdir()
  (private/'secrets.toml').write_text('placeholder = true')
  (private/'uat-approval.toml').write_text('placeholder = true')
  original=self.root.parent/'original.sqlite3';original.write_bytes(b'synthetic')
  (self.root.parent/'isolation.json').write_text(json.dumps(dict(workspace=str(self.root),database=str(original),production_database=str(original),development_localappdata=str(self.root.parent/'localappdata'))))
  with self.assertRaisesRegex(self.module.PreflightError,'SQLite path isolation'):self.module.preflight()

if __name__=='__main__':unittest.main()

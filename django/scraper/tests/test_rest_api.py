from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase
from rest_framework.test import APIClient


class RestApiTests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient(enforce_csrf_checks=True)

    def test_root_supports_json_and_browsable_api(self):
        response = self.client.get('/api/')
        self.assertEqual(response.json(), {'ok': True, 'service': 'zomato-api'})
        response = self.client.get('/api/', HTTP_ACCEPT='text/html')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'rest_framework')

    @patch('scraper.api.start_run')
    def test_create_parses_json_and_trims_city(self, start_run):
        run_uuid = uuid4()
        start_run.return_value = SimpleNamespace(pk=42, run_uuid=run_uuid)
        response = self.client.post('/api/runs/', {'city': ' Chennai '}, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), {'id': 42, 'run_uuid': str(run_uuid), 'city': 'Chennai'})
        start_run.assert_called_once_with('Chennai', fresh=True)

    @patch('scraper.api.start_run')
    def test_invalid_payloads_do_not_start_jobs(self, start_run):
        for data in ({}, {'city': '  '}, {'city': None}, [], {'city': ['Chennai']}):
            with self.subTest(data=data):
                response = self.client.post('/api/runs/', data, format='json')
                self.assertEqual(response.status_code, 400)
        response = self.client.post('/api/runs/', '{', content_type='application/json')
        self.assertEqual(response.status_code, 400)
        start_run.assert_not_called()

    def test_unsupported_method_returns_json_error(self):
        response = self.client.delete('/api/runs/')
        self.assertEqual(response.status_code, 405)
        self.assertIn('detail', response.json())

    def test_login_and_logout_require_csrf_even_for_anonymous_requests(self):
        for path in ('/api/auth/google/', '/api/auth/logout/'):
            with self.subTest(path=path):
                response = self.client.post(path, {}, format='json')
                self.assertEqual(response.status_code, 403)

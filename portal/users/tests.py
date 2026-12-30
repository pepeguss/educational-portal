from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

from django.test import Client, TestCase
from django.urls import reverse

from .models import Department, User


class LoginTests(TestCase):
    def test_self_registration_is_unavailable(self):
        registration_url = '/users/register/'
        self.assertNotContains(self.client.get(reverse('users:login')), registration_url)
        self.assertEqual(self.client.get(registration_url).status_code, 404)
        response = self.client.post(registration_url, {
            'username': 'visitor', 'password1': 'Visitor-9-password', 'full_name': 'Посетитель',
        })
        self.assertEqual(response.status_code, 404)
        self.assertFalse(User.objects.filter(username='visitor').exists())

    def test_invalid_credentials_show_feedback_and_valid_credentials_still_work(self):
        user = User.objects.create_user(username='worker', password='Correct-9-password')
        url = reverse('users:login')
        for username in [user.username, 'unknown']:
            with self.subTest(username=username):
                response = self.client.post(url, {'username': username, 'password': 'Wrong-password'})
                self.assertContains(response, 'Неверный логин или пароль.')
                self.assertContains(response, f'value="{username}"')
                self.assertNotContains(response, 'Wrong-password')
                self.assertNotIn('_auth_user_id', self.client.session)

        response = self.client.post(url, {'username': user.username, 'password': 'Correct-9-password'})
        self.assertRedirects(response, reverse('player:index'))
        self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))


class AccountCreationTests(TestCase):
    def setUp(self):
        self.url = reverse('player:admin_user_create')
        self.admin = User.objects.create_user(username='admin', role='admin')
        self.batch = {
            'full_name': ['Иванов Иван', 'Петрова Анна & Ко'],
            'username': ['ivanov', '000123'],
            'password': ['A!m5B7pX9t', ' =2+2&<PASS> '],
        }

    def test_only_portal_admin_can_access_page_and_create_accounts(self):
        self.assertEqual(self.client.post(self.url, self.batch).status_code, 302)
        worker = User.objects.create_user(username='worker')
        self.client.force_login(worker)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.batch).status_code, 403)
        self.assertFalse(User.objects.filter(username='ivanov').exists())

    def test_admin_creates_two_accounts_and_receives_excel_with_text_cells(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('player:admin_panel')), self.url)
        self.assertContains(self.client.get(self.url), 'Сгенерировать пароль')
        response = self.client.post(self.url, self.batch)
        self.assertEqual(response.status_code, 201)
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertIn('portal-accounts.xlsx', response.headers['Content-Disposition'])

        with ZipFile(BytesIO(response.content)) as archive:
            sheet = ElementTree.fromstring(archive.read('xl/worksheets/sheet1.xml'))
        namespace = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        rows = sheet.findall('x:sheetData/x:row', namespace)
        values = []
        for row in rows:
            cells = list(row)
            self.assertTrue(all(cell.attrib['t'] == 'inlineStr' for cell in cells))
            values.append([cell.find('x:is/x:t', namespace).text for cell in cells])
        self.assertEqual(values, [
            ['ФИО', 'Логин', 'Пароль'],
            ['Иванов Иван', 'ivanov', 'A!m5B7pX9t'],
            ['Петрова Анна & Ко', '000123', ' =2+2&<PASS> '],
        ])
        for username, password in zip(self.batch['username'], self.batch['password']):
            user = User.objects.get(username=username)
            self.assertNotEqual(user.password, password)
            self.assertTrue(user.check_password(password))
            self.assertEqual(user.role, 'user')

    def test_invalid_row_leaves_whole_batch_unsaved(self):
        self.client.force_login(self.admin)
        for changes in [
            {'username': ['ivanov', 'admin']},
            {'username': ['ivanov', 'ｉｖａｎｏｖ']},
            {'password': ['A!m5B7pX9t', '12345678']},
            {'full_name': ['Иванов Иван', '']},
        ]:
            with self.subTest(changes=changes):
                response = self.client.post(self.url, {**self.batch, **changes})
                self.assertEqual(response.status_code, 400)
                self.assertIn('2', response.json()['rows'])
                self.assertFalse(User.objects.filter(username='ivanov').exists())

        response = self.client.post(self.url, {
            field: [values[0]] for field, values in self.batch.items()
        })
        self.assertEqual(response.status_code, 201)
        self.assertTrue(User.objects.filter(username='ivanov').exists())


class AccountEditTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username='admin', role='admin')
        self.department = Department.objects.create(name='Производство')
        self.worker = User.objects.create_user(
            username='worker', full_name='Иванов Иван',
            password='Original-4-worker!',
        )
        self.worker.departments.add(self.department)
        self.url = reverse('player:admin_user_edit', args=[self.worker.pk])
        self.changes = {'username': 'employee', 'full_name': 'Петров Иван', 'password': ''}

    def test_only_portal_admin_can_access_and_submit_form(self):
        self.assertEqual(self.client.post(self.url, self.changes).status_code, 302)
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.changes).status_code, 403)
        self.worker.refresh_from_db()
        self.assertEqual(self.worker.username, 'worker')

    def test_admin_can_change_name_and_login_without_resetting_password(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('player:admin_panel')), self.url)
        page = self.client.get(self.url)
        self.assertContains(page, 'Иванов Иван')
        self.assertContains(page, 'value="worker"')
        self.assertNotContains(page, self.worker.password)

        old_hash = self.worker.password
        response = self.client.post(self.url, self.changes, follow=True)
        self.assertContains(response, 'Данные пользователя сохранены.')
        self.worker.refresh_from_db()
        self.assertEqual(self.worker.full_name, self.changes['full_name'])
        self.assertEqual(self.worker.username, self.changes['username'])
        self.assertEqual(self.worker.password, old_hash)
        self.assertEqual(self.worker.departments.get(), self.department)
        self.assertEqual(self.worker.role, 'user')

    def test_password_reset_allows_new_password_and_revokes_old_session(self):
        self.client.force_login(self.admin)
        employee_client = Client()
        employee_client.force_login(self.worker)
        new_password = 'Reset-8-Fresh!'
        response = self.client.post(self.url, {**self.changes, 'password': new_password})
        self.assertEqual(response.status_code, 302)
        self.worker.refresh_from_db()
        self.assertNotEqual(self.worker.password, new_password)
        index = reverse('player:index')
        self.assertEqual(employee_client.get(index).status_code, 302)
        self.assertFalse(employee_client.login(username='employee', password='Original-4-worker!'))
        self.assertTrue(employee_client.login(username='employee', password=new_password))

    def test_duplicate_login_or_invalid_password_leaves_account_unchanged(self):
        self.client.force_login(self.admin)
        for data, error in [
            ({'username': 'admin', 'password': 'Reset-8-Fresh!'}, 'Этот логин уже занят.'),
            ({'password': '12345678'}, 'состоит только из цифр'),
        ]:
            with self.subTest(data=data):
                response = self.client.post(self.url, {**self.changes, **data})
                self.assertContains(response, error)
                self.assertTrue(response.context['form'].errors)
                self.assertNotContains(response, data['password'])
                self.worker.refresh_from_db()
                self.assertEqual(self.worker.username, 'worker')
                self.assertEqual(self.worker.full_name, 'Иванов Иван')
                self.assertTrue(self.worker.check_password('Original-4-worker!'))

    def test_admin_can_change_own_password_without_losing_current_session(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('player:admin_user_edit', args=[self.admin.pk]), {
            'username': self.admin.username,
            'full_name': '',
            'password': 'New-7-Private!',
        })
        self.assertRedirects(response, reverse('player:admin_panel', query={'users': '1'}))
        self.assertEqual(self.client.session['_auth_user_id'], str(self.admin.pk))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password('New-7-Private!'))

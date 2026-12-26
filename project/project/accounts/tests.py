from django.test import TestCase
from django.urls import reverse
from .models import User


class PermissionTests(TestCase):
    def setUp(self):
        self.farmer = User.objects.create_user(
            username="farmer_test",
            email="farmer_test@example.com",
            password="password123",
            role=User.Role.FARMER,
        )
        self.admin = User.objects.create_user(
            username="admin_test",
            email="admin_test@example.com",
            password="password123",
            role=User.Role.ADMIN,
        )

    def test_login_with_username_or_email(self):
        resp1 = self.client.post(
            reverse("accounts:login"),
            {"username": "farmer_test", "password": "password123"},
        )
        self.assertEqual(resp1.status_code, 302)
        self.client.logout()

        resp2 = self.client.post(
            reverse("accounts:login"),
            {"username": "FARMER_TEST@EXAMPLE.COM", "password": "password123"},
        )
        self.assertEqual(resp2.status_code, 302)

    def test_register_requires_unique_email_when_provided(self):
        resp = self.client.post(
            reverse("accounts:register"),
            {
                "username": "unique_farmer_1",
                "email": "farmer_test@example.com",
                "password1": "StrongPass@1",
                "password2": "StrongPass@1",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "already exists")

    def test_register_multiple_users_without_email(self):
        resp1 = self.client.post(
            reverse("accounts:register"),
            {
                "username": "no_email_farmer_1",
                "email": "",
                "password1": "StrongPass@1",
                "password2": "StrongPass@1",
            },
        )
        self.assertEqual(resp1.status_code, 302)
        self.client.logout()

        resp2 = self.client.post(
            reverse("accounts:register"),
            {
                "username": "no_email_farmer_2",
                "email": "",
                "password1": "StrongPass@1",
                "password2": "StrongPass@1",
            },
        )
        self.assertEqual(resp2.status_code, 302)
        self.assertIsNone(User.objects.get(username="no_email_farmer_1").email)
        self.assertIsNone(User.objects.get(username="no_email_farmer_2").email)

    def test_farmer_cannot_access_adminpanel(self):
        self.client.login(username="farmer_test", password="password123")
        resp = self.client.get(reverse("adminpanel:dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/dashboard/", resp.url)

    def test_admin_cannot_access_farmer_predict_directly(self):
        self.client.login(username="admin_test", password="password123")
        resp = self.client.get(reverse("predictions:predict"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/adminpanel/", resp.url)

    def test_anonymous_redirected_from_dashboard(self):
        resp = self.client.get(reverse("predictions:dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/accounts/login/", resp.url)

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, Client
from django.urls import reverse

from .decorators import ADMIN_GROUP_NAME, SALES_STAFF_GROUP_NAME
from .models import (
    Branch, StaffBranch, Category, Supplier, Product, BranchStock,
    Order, OrderItem, StockTransfer, AuditLog, Notification,
)

User = get_user_model()


def make_product(name="Widget", cost=Decimal("5.00"), price=Decimal("10.00")):
    category = Category.objects.create(name=f"Category for {name}")
    supplier = Supplier.objects.create(name=f"Supplier for {name}", phone_number="0700000000")
    return Product.objects.create(name=name, category=category, supplier=supplier, cost_price=cost, selling_price=price)


def make_branch_stock(branch, product, quantity, threshold=3):
    return BranchStock.objects.create(branch=branch, product=product, quantity=quantity, low_stock_threshold=threshold)


class TransferSuccessTest(TestCase):
    """Successful transfer moves stock correctly between both branches."""

    def setUp(self):
        self.nairobi = Branch.objects.create(name="Nairobi", location="CBD")
        self.mombasa = Branch.objects.create(name="Mombasa", location="Nyali")
        self.user = User.objects.create_user(username="requester", password="testpass123")
        self.product = make_product()
        make_branch_stock(self.nairobi, self.product, quantity=20)
        make_branch_stock(self.mombasa, self.product, quantity=5)

    def test_successful_transfer_moves_stock_between_branches(self):
        transfer = StockTransfer.objects.create(
            source_branch=self.nairobi, destination_branch=self.mombasa,
            product=self.product, quantity=8, requested_by=self.user,
        )
        transfer.complete(actor=self.user)

        source_stock = BranchStock.objects.get(branch=self.nairobi, product=self.product)
        dest_stock = BranchStock.objects.get(branch=self.mombasa, product=self.product)
        transfer.refresh_from_db()

        self.assertEqual(source_stock.quantity, 12)  # 20 - 8
        self.assertEqual(dest_stock.quantity, 13)  # 5 + 8
        self.assertEqual(transfer.status, StockTransfer.STATUS_COMPLETED)

    def test_successful_transfer_creates_audit_log_entry(self):
        transfer = StockTransfer.objects.create(
            source_branch=self.nairobi, destination_branch=self.mombasa,
            product=self.product, quantity=8, requested_by=self.user,
        )
        transfer.complete(actor=self.user)
        log = AuditLog.objects.filter(action=AuditLog.ACTION_TRANSFER_COMPLETED).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.content_object, transfer)
        self.assertEqual(log.actor, self.user)


class TransferFailureTest(TestCase):
    """A failed transfer (insufficient source stock) leaves both branches unchanged."""

    def setUp(self):
        self.nairobi = Branch.objects.create(name="Nairobi")
        self.mombasa = Branch.objects.create(name="Mombasa")
        self.user = User.objects.create_user(username="requester2", password="testpass123")
        self.product = make_product()
        make_branch_stock(self.nairobi, self.product, quantity=5)
        make_branch_stock(self.mombasa, self.product, quantity=10)

    def test_insufficient_source_stock_prevents_transfer(self):
        transfer = StockTransfer.objects.create(
            source_branch=self.nairobi, destination_branch=self.mombasa,
            product=self.product, quantity=999, requested_by=self.user,
        )
        with self.assertRaises(ValidationError):
            transfer.complete(actor=self.user)

        source_stock = BranchStock.objects.get(branch=self.nairobi, product=self.product)
        dest_stock = BranchStock.objects.get(branch=self.mombasa, product=self.product)
        transfer.refresh_from_db()

        self.assertEqual(source_stock.quantity, 5)
        self.assertEqual(dest_stock.quantity, 10)
        self.assertEqual(transfer.status, StockTransfer.STATUS_PENDING)

    def test_cancelling_pending_transfer_does_not_touch_stock(self):
        transfer = StockTransfer.objects.create(
            source_branch=self.nairobi, destination_branch=self.mombasa,
            product=self.product, quantity=3, requested_by=self.user,
        )
        transfer.cancel(actor=self.user)
        source_stock = BranchStock.objects.get(branch=self.nairobi, product=self.product)
        dest_stock = BranchStock.objects.get(branch=self.mombasa, product=self.product)
        self.assertEqual(source_stock.quantity, 5)
        self.assertEqual(dest_stock.quantity, 10)
        self.assertEqual(transfer.status, StockTransfer.STATUS_CANCELLED)

    def test_source_and_destination_cannot_be_the_same_branch(self):
        transfer = StockTransfer(
            source_branch=self.nairobi, destination_branch=self.nairobi,
            product=self.product, quantity=1, requested_by=self.user,
        )
        with self.assertRaises(ValidationError):
            transfer.full_clean()


class BranchIsolationTest(TestCase):
    """Sales Staff cannot access another branch's data - enforced at the
    queryset level, not just hidden in templates."""

    def setUp(self):
        self.nairobi = Branch.objects.create(name="Nairobi")
        self.mombasa = Branch.objects.create(name="Mombasa")

        sales_group, _ = Group.objects.get_or_create(name=SALES_STAFF_GROUP_NAME)

        self.nairobi_staff = User.objects.create_user(username="nairobi_staff", password="testpass123")
        self.nairobi_staff.groups.add(sales_group)
        StaffBranch.objects.create(user=self.nairobi_staff, branch=self.nairobi)

        self.mombasa_staff = User.objects.create_user(username="mombasa_staff", password="testpass123")
        self.mombasa_staff.groups.add(sales_group)
        StaffBranch.objects.create(user=self.mombasa_staff, branch=self.mombasa)

        self.product = make_product()
        make_branch_stock(self.nairobi, self.product, quantity=10)
        make_branch_stock(self.mombasa, self.product, quantity=10)

        self.mombasa_order = Order.objects.create(
            branch=self.mombasa, customer_name="Mombasa Customer", staff=self.mombasa_staff
        )

        self.client = Client()

    def test_sales_staff_cannot_see_another_branchs_order_in_list(self):
        self.client.login(username="nairobi_staff", password="testpass123")
        response = self.client.get(reverse("inventory:order_list"))
        self.assertNotContains(response, "Mombasa Customer")

    def test_sales_staff_cannot_view_another_branchs_order_by_url(self):
        self.client.login(username="nairobi_staff", password="testpass123")
        response = self.client.get(reverse("inventory:order_detail", args=[self.mombasa_order.pk]))
        # Fetched via a branch-filtered queryset, so a different branch's
        # order simply doesn't exist as far as this user's queryset is
        # concerned - a 404, not a 403, since the object isn't "found"
        # to be denied in the first place.
        self.assertEqual(response.status_code, 404)

    def test_sales_staff_cannot_see_another_branchs_stock(self):
        self.client.login(username="nairobi_staff", password="testpass123")
        response = self.client.get(reverse("inventory:stock_list"))
        self.assertNotContains(response, "Mombasa")

    def test_admin_can_see_both_branches_orders(self):
        admin_group, _ = Group.objects.get_or_create(name=ADMIN_GROUP_NAME)
        admin_user = User.objects.create_user(username="admin_user", password="testpass123")
        admin_user.groups.add(admin_group)
        self.client.login(username="admin_user", password="testpass123")
        response = self.client.get(reverse("inventory:order_list"))
        self.assertContains(response, "Mombasa Customer")


class LowStockNotificationTest(TestCase):
    """Low-stock notification works correctly - both the DB record and
    the (console-backend) email are produced when stock drops below the
    branch's threshold."""

    def setUp(self):
        self.branch = Branch.objects.create(name="Nairobi")
        self.user = User.objects.create_user(username="staffuser", password="testpass123")
        self.product = make_product()

    def test_completing_order_below_threshold_creates_notification(self):
        make_branch_stock(self.branch, self.product, quantity=10, threshold=5)
        order = Order.objects.create(branch=self.branch, customer_name="Cust", staff=self.user)
        OrderItem.objects.create(order=order, product=self.product, quantity=7, selling_price=self.product.selling_price)

        self.assertEqual(Notification.objects.count(), 0)
        order.complete(actor=self.user)

        # 10 - 7 = 3, which is below the threshold of 5.
        notification = Notification.objects.filter(branch=self.branch, product=self.product).first()
        self.assertIsNotNone(notification)
        self.assertIn("Low stock", notification.message)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.product.name, mail.outbox[0].subject)

    def test_stock_staying_above_threshold_does_not_notify(self):
        make_branch_stock(self.branch, self.product, quantity=10, threshold=2)
        order = Order.objects.create(branch=self.branch, customer_name="Cust", staff=self.user)
        OrderItem.objects.create(order=order, product=self.product, quantity=3, selling_price=self.product.selling_price)

        order.complete(actor=self.user)

        # 10 - 3 = 7, still above threshold of 2.
        self.assertEqual(Notification.objects.filter(branch=self.branch, product=self.product).count(), 0)
        self.assertEqual(len(mail.outbox), 0)


class AdminDashboardBranchFilterTest(TestCase):
    """Admin can filter the dashboard by branch."""

    def setUp(self):
        self.nairobi = Branch.objects.create(name="Nairobi")
        self.mombasa = Branch.objects.create(name="Mombasa")
        admin_group, _ = Group.objects.get_or_create(name=ADMIN_GROUP_NAME)
        self.admin_user = User.objects.create_user(username="admin_user", password="testpass123")
        self.admin_user.groups.add(admin_group)
        self.product = make_product(price=Decimal("20.00"))
        make_branch_stock(self.nairobi, self.product, quantity=50)
        make_branch_stock(self.mombasa, self.product, quantity=50)
        self.client = Client()
        self.client.login(username="admin_user", password="testpass123")

    def _complete_order_at(self, branch, quantity):
        order = Order.objects.create(branch=branch, customer_name="Cust", staff=self.admin_user)
        OrderItem.objects.create(order=order, product=self.product, quantity=quantity, selling_price=self.product.selling_price)
        order.complete(actor=self.admin_user)

    def test_admin_dashboard_filtered_to_one_branch_only_counts_that_branch(self):
        self._complete_order_at(self.nairobi, 3)
        self._complete_order_at(self.mombasa, 5)

        response = self.client.get(reverse("inventory:dashboard"), {"branch": self.nairobi.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_revenue"], Decimal("60.00"))  # 3 * 20
        self.assertEqual(response.context["completed_orders_count"], 1)

    def test_admin_dashboard_without_filter_is_global(self):
        self._complete_order_at(self.nairobi, 3)
        self._complete_order_at(self.mombasa, 5)

        response = self.client.get(reverse("inventory:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_revenue"], Decimal("160.00"))  # (3+5) * 20
        self.assertEqual(response.context["completed_orders_count"], 2)

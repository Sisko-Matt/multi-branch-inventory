from decimal import Decimal

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q


class Branch(models.Model):
    name = models.CharField(max_length=150, unique=True)
    location = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class StaffBranch(models.Model):
    """
    Links a Sales Staff user to exactly one branch. Admins deliberately
    have no row here - get_user_branch() below returns None for them,
    which every branch-filtered view/queryset treats as "unrestricted,
    show everything" rather than "restricted to nothing."

    A OneToOne (not a FK on User, and not a branch FK added directly to
    the built-in User model) was used specifically so the built-in
    django.contrib.auth.User model never needs modifying or swapping for
    a custom user model - this bolts branch membership on as a separate,
    optional table instead.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_branch"
    )
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="staff")

    def __str__(self):
        return f"{self.user.username} @ {self.branch.name}"


def get_user_branch(user):
    """
    Returns the Branch a user is restricted to, or None if they're
    unrestricted (Admins/superusers, or any user with no StaffBranch row).

    This is the single function every branch-filtered queryset in the
    app calls - one place to change the "who can see what" rule instead
    of it being reimplemented per view.
    """
    if user.is_superuser or user.groups.filter(name="Admin").exists():
        return None
    try:
        return user.staff_branch.branch
    except StaffBranch.DoesNotExist:
        return None


class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.name

    def clean(self):
        if not self.name or not self.name.strip():
            raise ValidationError({"name": "Category name should not be empty."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Supplier(models.Model):
    name = models.CharField(max_length=150)
    phone_number = models.CharField(max_length=20)
    email = models.EmailField(blank=True)
    address = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        if not self.phone_number or not self.phone_number.strip():
            raise ValidationError({"phone_number": "Phone number should not be empty."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Product(models.Model):
    """
    Note: unlike the previous (single-branch) project, this Product has
    NO quantity_in_stock or low_stock_threshold field. Stock is now
    entirely a per-branch concept, tracked in BranchStock below - a
    product's "how many do we have" only makes sense per branch, so it
    doesn't belong on Product itself anymore.
    """

    name = models.CharField(max_length=150)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="products")
    cost_price = models.DecimalField(max_digits=10, decimal_places=2)
    selling_price = models.DecimalField(max_digits=10, decimal_places=2)
    date_added = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(check=Q(cost_price__gte=0), name="product_cost_price_gte_0"),
            models.CheckConstraint(check=Q(selling_price__gte=0), name="product_selling_price_gte_0"),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        errors = {}
        if self.cost_price is not None and self.cost_price < 0:
            errors["cost_price"] = "Cost price cannot be negative."
        if self.selling_price is not None and self.selling_price < 0:
            errors["selling_price"] = "Selling price cannot be negative."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class BranchStock(models.Model):
    """One row per (branch, product) pair - how many of a product a
    specific branch currently has, and at what quantity that branch
    considers itself "low stock" for that product."""

    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name="stock_rows")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="branch_stock_rows")
    quantity = models.PositiveIntegerField(default=0)
    low_stock_threshold = models.PositiveIntegerField(default=5)

    class Meta:
        ordering = ["branch__name", "product__name"]
        constraints = [
            models.UniqueConstraint(fields=["branch", "product"], name="unique_branch_product_stock"),
            models.CheckConstraint(check=Q(quantity__gte=0), name="branchstock_quantity_gte_0"),
            models.CheckConstraint(check=Q(low_stock_threshold__gte=0), name="branchstock_threshold_gte_0"),
        ]

    def __str__(self):
        return f"{self.product.name} @ {self.branch.name}: {self.quantity}"

    def clean(self):
        errors = {}
        if self.quantity is not None and self.quantity < 0:
            errors["quantity"] = "Stock quantity cannot be negative."
        if self.low_stock_threshold is not None and self.low_stock_threshold < 0:
            errors["low_stock_threshold"] = "Low stock threshold cannot be negative."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def is_low_stock(self):
        return self.quantity < self.low_stock_threshold


class PriceOverrideLog(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="override_logs")
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    cost_price_at_override = models.DecimalField(max_digits=10, decimal_places=2)
    selling_price_at_override = models.DecimalField(max_digits=10, decimal_places=2)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"Override on {self.product.name} at {self.timestamp:%Y-%m-%d %H:%M}"


class AuditLog(models.Model):
    """
    Generic audit trail. Uses a GenericForeignKey (content_type +
    object_id) rather than a separate nullable FK per possible model
    (order, transfer, branchstock, ...) - one log table can point at any
    model in the project, present or future, without a schema change
    each time a new kind of loggable action is added.
    """

    ACTION_ORDER_COMPLETED = "order_completed"
    ACTION_ORDER_CANCELLED = "order_cancelled"
    ACTION_TRANSFER_COMPLETED = "transfer_completed"
    ACTION_TRANSFER_CANCELLED = "transfer_cancelled"
    ACTION_STOCK_ADJUSTED = "stock_adjusted"

    ACTION_CHOICES = [
        (ACTION_ORDER_COMPLETED, "Order completed"),
        (ACTION_ORDER_CANCELLED, "Order cancelled"),
        (ACTION_TRANSFER_COMPLETED, "Transfer completed"),
        (ACTION_TRANSFER_CANCELLED, "Transfer cancelled"),
        (ACTION_STOCK_ADJUSTED, "Stock manually adjusted"),
    ]

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="audit_logs"
    )
    action = models.CharField(max_length=30, choices=ACTION_CHOICES)
    description = models.TextField()
    timestamp = models.DateTimeField(auto_now_add=True)

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, null=True, blank=True)
    object_id = models.PositiveIntegerField(null=True, blank=True)
    content_object = GenericForeignKey("content_type", "object_id")

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        who = self.actor.username if self.actor else "system"
        return f"[{self.timestamp:%Y-%m-%d %H:%M}] {who}: {self.get_action_display()}"

    @classmethod
    def log(cls, actor, action, description, obj=None):
        content_type = ContentType.objects.get_for_model(obj) if obj is not None else None
        object_id = obj.pk if obj is not None else None
        return cls.objects.create(
            actor=actor, action=action, description=description,
            content_type=content_type, object_id=object_id,
        )


class Notification(models.Model):
    """Recorded whenever a branch's stock for a product falls below that
    row's low_stock_threshold. Also mirrored out via Django's email
    backend (console/file in dev, per the assessment's instructions) so
    there's a visible "delivery" of the notification, not just a DB row."""

    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name="notifications")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="notifications")
    message = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.message


class Order(models.Model):
    STATUS_PENDING = "pending"
    STATUS_COMPLETED = "completed"
    STATUS_CANCELLED = "cancelled"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="orders")
    customer_name = models.CharField(max_length=150)
    customer_phone = models.CharField(max_length=20, blank=True)
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders")
    date = models.DateField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"Order #{self.pk} - {self.customer_name} ({self.branch.name})"

    @property
    def total_amount(self):
        return sum((item.subtotal for item in self.items.all()), Decimal("0.00"))

    def _quantity_needed_by_product(self):
        needed = {}
        for item in self.items.all():
            needed[item.product_id] = needed.get(item.product_id, 0) + item.quantity
        return needed

    def complete(self, actor=None):
        if self.status == self.STATUS_COMPLETED:
            return

        needed_by_product = self._quantity_needed_by_product()
        if not needed_by_product:
            raise ValidationError("Cannot complete an order with no items.")

        with transaction.atomic():
            # Lock this branch's BranchStock rows for the involved
            # products - same reasoning as the previous project's fix:
            # closes the check-then-deduct race window between two
            # concurrent completions touching the same branch stock.
            locked_stock = {
                s.product_id: s
                for s in BranchStock.objects.select_for_update().filter(
                    branch=self.branch, product_id__in=needed_by_product.keys()
                )
            }

            insufficient = []
            for product_id, needed in needed_by_product.items():
                stock_row = locked_stock.get(product_id)
                available = stock_row.quantity if stock_row else 0
                if needed > available:
                    insufficient.append((product_id, available, needed))
            if insufficient:
                details = ", ".join(
                    f"product #{pid} (have {have}, need {need})"
                    for pid, have, need in insufficient
                )
                raise ValidationError(f"Insufficient stock at {self.branch.name} for: {details}")

            for product_id, needed in needed_by_product.items():
                BranchStock.objects.filter(
                    branch=self.branch, product_id=product_id
                ).update(quantity=F("quantity") - needed)

            self.status = self.STATUS_COMPLETED
            self.save(update_fields=["status"])

        AuditLog.log(
            actor=actor or self.staff, action=AuditLog.ACTION_ORDER_COMPLETED,
            description=f"Order #{self.pk} completed at {self.branch.name} for {self.customer_name}.",
            obj=self,
        )
        check_low_stock_and_notify(self.branch, needed_by_product.keys())

    def cancel(self, actor=None):
        if self.status == self.STATUS_CANCELLED:
            return

        with transaction.atomic():
            if self.status == self.STATUS_COMPLETED:
                needed_by_product = self._quantity_needed_by_product()
                list(
                    BranchStock.objects.select_for_update().filter(
                        branch=self.branch, product_id__in=needed_by_product.keys()
                    )
                )
                for product_id, needed in needed_by_product.items():
                    BranchStock.objects.filter(
                        branch=self.branch, product_id=product_id
                    ).update(quantity=F("quantity") + needed)
            self.status = self.STATUS_CANCELLED
            self.save(update_fields=["status"])

        AuditLog.log(
            actor=actor or self.staff, action=AuditLog.ACTION_ORDER_CANCELLED,
            description=f"Order #{self.pk} cancelled at {self.branch.name}.",
            obj=self,
        )


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="order_items")
    quantity = models.PositiveIntegerField()
    selling_price = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.quantity} x {self.product.name}"

    @property
    def subtotal(self):
        return self.quantity * self.selling_price

    def clean(self):
        if self.quantity is not None and self.quantity <= 0:
            raise ValidationError({"quantity": "Quantity must be greater than zero."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class StockTransfer(models.Model):
    STATUS_PENDING = "pending"
    STATUS_IN_TRANSIT = "in_transit"
    STATUS_COMPLETED = "completed"
    STATUS_CANCELLED = "cancelled"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_IN_TRANSIT, "In Transit"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    source_branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="transfers_out")
    destination_branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="transfers_in")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="transfers")
    quantity = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="transfers_requested")
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"Transfer #{self.pk}: {self.quantity} x {self.product.name} ({self.source_branch} -> {self.destination_branch})"

    def clean(self):
        errors = {}
        if self.source_branch_id and self.destination_branch_id and self.source_branch_id == self.destination_branch_id:
            errors["destination_branch"] = "Source and destination branch cannot be the same."
        if self.quantity is not None and self.quantity <= 0:
            errors["quantity"] = "Quantity must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def complete(self, actor=None):
        """
        Deducts from source, adds to destination, in one atomic
        transaction - locking BOTH BranchStock rows first (source and
        destination, always in a fixed order - by primary key - to avoid
        a deadlock if two transfers are being completed concurrently in
        opposite directions between the same two branches).
        """
        if self.status == self.STATUS_COMPLETED:
            return

        with transaction.atomic():
            source_stock, _ = BranchStock.objects.get_or_create(
                branch=self.source_branch, product=self.product,
                defaults={"quantity": 0},
            )
            dest_stock, _ = BranchStock.objects.get_or_create(
                branch=self.destination_branch, product=self.product,
                defaults={"quantity": 0},
            )

            # Lock both rows in a consistent order (by pk) regardless of
            # which is source/destination, so two transfers moving stock
            # in opposite directions between the same two branches can
            # never deadlock waiting on each other's locks.
            ids_in_order = sorted([source_stock.pk, dest_stock.pk])
            locked = {
                s.pk: s for s in BranchStock.objects.select_for_update().filter(pk__in=ids_in_order)
            }
            source_stock = locked[source_stock.pk]
            dest_stock = locked[dest_stock.pk]

            if self.quantity > source_stock.quantity:
                raise ValidationError(
                    f"Insufficient stock at {self.source_branch.name} for {self.product.name} "
                    f"(have {source_stock.quantity}, need {self.quantity})."
                )

            BranchStock.objects.filter(pk=source_stock.pk).update(quantity=F("quantity") - self.quantity)
            BranchStock.objects.filter(pk=dest_stock.pk).update(quantity=F("quantity") + self.quantity)

            self.status = self.STATUS_COMPLETED
            self.save(update_fields=["status"])

        AuditLog.log(
            actor=actor or self.requested_by, action=AuditLog.ACTION_TRANSFER_COMPLETED,
            description=(
                f"Transfer #{self.pk} completed: {self.quantity} x {self.product.name} "
                f"moved from {self.source_branch.name} to {self.destination_branch.name}."
            ),
            obj=self,
        )
        check_low_stock_and_notify(self.source_branch, [self.product_id])

    def cancel(self, actor=None):
        """Cancelling a Pending or In Transit transfer never touches
        stock, since nothing was deducted yet - stock only moves at
        completion time, not at request/in-transit time."""
        if self.status == self.STATUS_CANCELLED:
            return
        if self.status == self.STATUS_COMPLETED:
            raise ValidationError("A completed transfer cannot be cancelled.")
        self.status = self.STATUS_CANCELLED
        self.save(update_fields=["status"])

        AuditLog.log(
            actor=actor or self.requested_by, action=AuditLog.ACTION_TRANSFER_CANCELLED,
            description=f"Transfer #{self.pk} cancelled ({self.source_branch.name} -> {self.destination_branch.name}).",
            obj=self,
        )


def check_low_stock_and_notify(branch, product_ids):
    """
    Called after any stock-reducing operation. For each given product at
    the given branch, if the resulting stock is now below that row's
    low_stock_threshold, records a Notification and also sends it
    through Django's email backend (console/file in dev - see settings).
    """
    from django.core.mail import send_mail

    low_rows = BranchStock.objects.filter(
        branch=branch, product_id__in=product_ids, quantity__lt=F("low_stock_threshold")
    ).select_related("product")

    for row in low_rows:
        message = (
            f"Low stock at {branch.name}: {row.product.name} is at "
            f"{row.quantity} (threshold {row.low_stock_threshold})."
        )
        Notification.objects.create(branch=branch, product=row.product, message=message)
        send_mail(
            subject=f"Low stock alert: {row.product.name} at {branch.name}",
            message=message,
            from_email="noreply@multibranchinventory.local",
            recipient_list=["stock-alerts@multibranchinventory.local"],
            fail_silently=True,
        )

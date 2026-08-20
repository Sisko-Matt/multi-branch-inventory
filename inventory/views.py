import csv
import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError, PermissionDenied
from django.db.models import Sum, F, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from .decorators import admin_required, is_admin_user, branch_scoped_queryset, require_branch_access
from .forms import (
    BranchForm, CategoryForm, SupplierForm, ProductForm, OrderForm, OrderItemFormSet,
    StockTransferForm, BranchStockAdjustForm,
)
from .models import (
    Branch, Category, Supplier, Product, BranchStock, Order, OrderItem,
    StockTransfer, AuditLog, Notification, PriceOverrideLog, get_user_branch,
)


@login_required
def post_login_redirect(request):
    if is_admin_user(request.user):
        return redirect("inventory:dashboard")
    return redirect("inventory:order_create")


def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


@login_required
def dashboard(request):
    """
    Sales Staff see stats for their own branch only, with no branch
    selector. Admins see a global dashboard by default, with an optional
    ?branch=<id> filter that narrows every stat to one branch - the same
    underlying queries either way, just with a different (or absent)
    branch filter applied.
    """
    user_branch = get_user_branch(request.user)
    admin = is_admin_user(request.user)

    if user_branch is not None:
        selected_branch = user_branch
    else:
        branch_id = request.GET.get("branch", "").strip()
        selected_branch = Branch.objects.filter(pk=branch_id).first() if branch_id else None

    from_date = _parse_date(request.GET.get("from_date", ""))
    to_date = _parse_date(request.GET.get("to_date", ""))

    orders = Order.objects.all()
    stock_rows = BranchStock.objects.select_related("product", "branch")
    transfers = StockTransfer.objects.all()

    if selected_branch is not None:
        orders = orders.filter(branch=selected_branch)
        stock_rows = stock_rows.filter(branch=selected_branch)
        transfers = transfers.filter(Q(source_branch=selected_branch) | Q(destination_branch=selected_branch))
    elif user_branch is not None:
        orders = orders.filter(branch=user_branch)
        stock_rows = stock_rows.filter(branch=user_branch)
        transfers = transfers.filter(Q(source_branch=user_branch) | Q(destination_branch=user_branch))

    if from_date:
        orders = orders.filter(date__gte=from_date)
    if to_date:
        orders = orders.filter(date__lte=to_date)

    low_stock_rows = stock_rows.filter(quantity__lt=F("low_stock_threshold"))
    stock_value = stock_rows.aggregate(
        total=Sum(F("quantity") * F("product__cost_price"))
    )["total"] or 0

    completed_orders = orders.filter(status=Order.STATUS_COMPLETED)
    total_revenue = OrderItem.objects.filter(
        order__in=completed_orders
    ).aggregate(total=Sum(F("quantity") * F("selling_price")))["total"] or 0

    pending_transfers_in = transfers.filter(
        status__in=[StockTransfer.STATUS_PENDING, StockTransfer.STATUS_IN_TRANSIT],
        destination_branch=selected_branch or user_branch,
    ).count() if (selected_branch or user_branch) else transfers.filter(
        status__in=[StockTransfer.STATUS_PENDING, StockTransfer.STATUS_IN_TRANSIT]
    ).count()
    pending_transfers_out = transfers.filter(
        status__in=[StockTransfer.STATUS_PENDING, StockTransfer.STATUS_IN_TRANSIT],
        source_branch=selected_branch or user_branch,
    ).count() if (selected_branch or user_branch) else 0

    context = {
        "is_global_view": admin and selected_branch is None,
        "selected_branch": selected_branch,
        "branches": Branch.objects.all() if admin else None,
        "stock_value": stock_value,
        "low_stock_rows": low_stock_rows,
        "total_orders": orders.count(),
        "completed_orders_count": completed_orders.count(),
        "pending_orders_count": orders.filter(status=Order.STATUS_PENDING).count(),
        "total_revenue": total_revenue,
        "pending_transfers_in": pending_transfers_in,
        "pending_transfers_out": pending_transfers_out,
        "from_date": request.GET.get("from_date", ""),
        "to_date": request.GET.get("to_date", ""),
    }
    return render(request, "inventory/dashboard.html", context)


# ------------------------------------------------------------ Branches (Admin)

@admin_required
def branch_list(request):
    return render(request, "inventory/branch_list.html", {"branches": Branch.objects.all()})


@admin_required
def branch_create(request):
    if request.method == "POST":
        form = BranchForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect("inventory:branch_list")
    else:
        form = BranchForm()
    return render(request, "inventory/branch_form.html", {"form": form, "title": "Add Branch"})


# ---------------------------------------------------------- Products (Admin)

@admin_required
def product_list(request):
    return render(request, "inventory/product_list.html", {"products": Product.objects.select_related("category", "supplier")})


@admin_required
def product_create(request):
    if request.method == "POST":
        form = ProductForm(request.POST)
        if form.is_valid():
            is_override = form.is_price_override
            product = form.save()
            if is_override:
                PriceOverrideLog.objects.create(
                    product=product, staff=request.user,
                    cost_price_at_override=product.cost_price,
                    selling_price_at_override=product.selling_price,
                )
                messages.warning(request, f"Saved '{product.name}' with a below-cost selling price. This override was logged.")
            return redirect("inventory:product_list")
    else:
        form = ProductForm()
    return render(request, "inventory/product_form.html", {"form": form, "title": "Add Product"})


@admin_required
def category_list(request):
    return render(request, "inventory/category_list.html", {"categories": Category.objects.all()})


@admin_required
def category_create(request):
    if request.method == "POST":
        form = CategoryForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect("inventory:category_list")
    else:
        form = CategoryForm()
    return render(request, "inventory/category_form.html", {"form": form, "title": "Add Category"})


@admin_required
def supplier_list(request):
    return render(request, "inventory/supplier_list.html", {"suppliers": Supplier.objects.all()})


@admin_required
def supplier_create(request):
    if request.method == "POST":
        form = SupplierForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect("inventory:supplier_list")
    else:
        form = SupplierForm()
    return render(request, "inventory/supplier_form.html", {"form": form, "title": "Add Supplier"})


# --------------------------------------------------------------- Branch Stock

@login_required
def stock_list(request):
    """Branch-scoped: Sales Staff see only their branch's stock rows,
    enforced via branch_scoped_queryset() at the DB level, not a
    template-level filter."""
    stock = BranchStock.objects.select_related("branch", "product")
    stock = branch_scoped_queryset(request, stock)
    branch_id = request.GET.get("branch", "").strip()
    if is_admin_user(request.user) and branch_id:
        stock = stock.filter(branch_id=branch_id)
    return render(request, "inventory/stock_list.html", {
        "stock_rows": stock,
        "branches": Branch.objects.all() if is_admin_user(request.user) else None,
    })


@admin_required
def stock_adjust(request, pk):
    """Manual stock correction - Admin only, always logged to AuditLog."""
    stock_row = get_object_or_404(BranchStock.objects.select_related("branch", "product"), pk=pk)
    if request.method == "POST":
        form = BranchStockAdjustForm(request.POST)
        if form.is_valid():
            old_quantity = stock_row.quantity
            new_quantity = form.cleaned_data["new_quantity"]
            reason = form.cleaned_data.get("reason", "")
            stock_row.quantity = new_quantity
            stock_row.save(update_fields=["quantity"])
            AuditLog.log(
                actor=request.user, action=AuditLog.ACTION_STOCK_ADJUSTED,
                description=(
                    f"Stock for {stock_row.product.name} at {stock_row.branch.name} "
                    f"manually adjusted from {old_quantity} to {new_quantity}."
                    + (f" Reason: {reason}" if reason else "")
                ),
                obj=stock_row,
            )
            from .models import check_low_stock_and_notify
            check_low_stock_and_notify(stock_row.branch, [stock_row.product_id])
            messages.success(request, f"Stock updated to {new_quantity}.")
            return redirect("inventory:stock_list")
    else:
        form = BranchStockAdjustForm(initial={"new_quantity": stock_row.quantity})
    return render(request, "inventory/stock_adjust_form.html", {"form": form, "stock_row": stock_row})


# --------------------------------------------------------------------- Orders

@login_required
def order_list(request):
    orders = Order.objects.select_related("staff", "branch").prefetch_related("items__product")
    orders = branch_scoped_queryset(request, orders)
    status = request.GET.get("status", "").strip()
    if status:
        orders = orders.filter(status=status)
    return render(request, "inventory/order_list.html", {"orders": orders, "status": status, "status_choices": Order.STATUS_CHOICES})


@login_required
def order_create(request):
    user_branch = get_user_branch(request.user)
    if user_branch is None and not is_admin_user(request.user):
        raise PermissionDenied
    if request.method == "POST":
        order_form = OrderForm(request.POST)
        formset = OrderItemFormSet(request.POST)
        if order_form.is_valid() and formset.is_valid():
            has_item = any(
                form.cleaned_data and not form.cleaned_data.get("DELETE", False)
                for form in formset.forms if form.cleaned_data
            )
            if not has_item:
                messages.error(request, "An order must have at least one item.")
            else:
                order = order_form.save(commit=False)
                order.staff = request.user
                # Admins creating an order need a branch too - default to
                # the first branch if they somehow have none selected;
                # in practice the order form for admins would include a
                # branch selector (kept out of this minimal template pass
                # for brevity, but the model/view already support it).
                order.branch = user_branch or Branch.objects.first()
                order.save()
                for item_form in formset.forms:
                    if not item_form.cleaned_data or item_form.cleaned_data.get("DELETE", False):
                        continue
                    product = item_form.cleaned_data.get("product")
                    quantity = item_form.cleaned_data.get("quantity")
                    if not product or not quantity:
                        continue
                    OrderItem.objects.create(
                        order=order, product=product, quantity=quantity,
                        selling_price=product.selling_price,
                    )
                messages.success(request, f"Order #{order.pk} created as Pending.")
                return redirect("inventory:order_list")
    else:
        order_form = OrderForm()
        formset = OrderItemFormSet()
    return render(request, "inventory/order_form.html", {"order_form": order_form, "formset": formset})


@login_required
def order_detail(request, pk):
    orders = branch_scoped_queryset(request, Order.objects.prefetch_related("items__product"))
    order = get_object_or_404(orders, pk=pk)
    return render(request, "inventory/order_detail.html", {"order": order})


@login_required
def order_complete(request, pk):
    if request.method != "POST":
        return redirect("inventory:order_detail", pk=pk)
    orders = branch_scoped_queryset(request, Order.objects)
    order = get_object_or_404(orders, pk=pk)
    try:
        order.complete(actor=request.user)
        messages.success(request, f"Order #{order.pk} completed. Stock updated.")
    except ValidationError as e:
        messages.error(request, f"Could not complete order #{order.pk}: {e.message if hasattr(e, 'message') else e}")
    return redirect("inventory:order_detail", pk=pk)


@login_required
def order_cancel(request, pk):
    if request.method != "POST":
        return redirect("inventory:order_detail", pk=pk)
    orders = branch_scoped_queryset(request, Order.objects)
    order = get_object_or_404(orders, pk=pk)
    order.cancel(actor=request.user)
    messages.success(request, f"Order #{order.pk} cancelled.")
    return redirect("inventory:order_detail", pk=pk)


# ---------------------------------------------------------------- Transfers

@login_required
def transfer_list(request):
    """Sales Staff see transfers involving their branch (either as
    source or destination); Admins see all."""
    transfers = StockTransfer.objects.select_related("source_branch", "destination_branch", "product", "requested_by")
    user_branch = get_user_branch(request.user)
    if user_branch is not None:
        transfers = transfers.filter(Q(source_branch=user_branch) | Q(destination_branch=user_branch))
    status = request.GET.get("status", "").strip()
    if status:
        transfers = transfers.filter(status=status)
    return render(request, "inventory/transfer_list.html", {
        "transfers": transfers, "status": status, "status_choices": StockTransfer.STATUS_CHOICES,
    })


@login_required
def transfer_create(request):
    if request.method == "POST":
        form = StockTransferForm(request.POST)
        if form.is_valid():
            transfer = form.save(commit=False)
            transfer.requested_by = request.user
            transfer.save()
            messages.success(request, f"Transfer #{transfer.pk} created as Pending.")
            return redirect("inventory:transfer_list")
    else:
        form = StockTransferForm()
        user_branch = get_user_branch(request.user)
        if user_branch is not None:
            form.fields["source_branch"].initial = user_branch
    return render(request, "inventory/transfer_form.html", {"form": form})


@login_required
def transfer_detail(request, pk):
    transfers = StockTransfer.objects.select_related("source_branch", "destination_branch", "product")
    user_branch = get_user_branch(request.user)
    if user_branch is not None:
        transfers = transfers.filter(Q(source_branch=user_branch) | Q(destination_branch=user_branch))
    transfer = get_object_or_404(transfers, pk=pk)
    return render(request, "inventory/transfer_detail.html", {"transfer": transfer})


def _get_accessible_transfer_or_404(request, pk):
    transfers = StockTransfer.objects.all()
    user_branch = get_user_branch(request.user)
    if user_branch is not None:
        transfers = transfers.filter(Q(source_branch=user_branch) | Q(destination_branch=user_branch))
    return get_object_or_404(transfers, pk=pk)


@login_required
def transfer_complete(request, pk):
    if request.method != "POST":
        return redirect("inventory:transfer_detail", pk=pk)
    transfer = _get_accessible_transfer_or_404(request, pk)
    try:
        transfer.complete(actor=request.user)
        messages.success(request, f"Transfer #{transfer.pk} completed.")
    except ValidationError as e:
        messages.error(request, f"Could not complete transfer #{transfer.pk}: {e.message if hasattr(e, 'message') else e}")
    return redirect("inventory:transfer_detail", pk=pk)


@login_required
def transfer_set_in_transit(request, pk):
    if request.method != "POST":
        return redirect("inventory:transfer_detail", pk=pk)
    transfer = _get_accessible_transfer_or_404(request, pk)
    if transfer.status == StockTransfer.STATUS_PENDING:
        transfer.status = StockTransfer.STATUS_IN_TRANSIT
        transfer.save(update_fields=["status"])
        messages.success(request, f"Transfer #{transfer.pk} marked In Transit.")
    return redirect("inventory:transfer_detail", pk=pk)


@login_required
def transfer_cancel(request, pk):
    if request.method != "POST":
        return redirect("inventory:transfer_detail", pk=pk)
    transfer = _get_accessible_transfer_or_404(request, pk)
    try:
        transfer.cancel(actor=request.user)
        messages.success(request, f"Transfer #{transfer.pk} cancelled.")
    except ValidationError as e:
        messages.error(request, str(e))
    return redirect("inventory:transfer_detail", pk=pk)


# -------------------------------------------------------------- Audit / Notif

@admin_required
def audit_log_list(request):
    logs = AuditLog.objects.select_related("actor", "content_type")[:200]
    return render(request, "inventory/audit_log_list.html", {"logs": logs})


@login_required
def notification_list(request):
    notifications = Notification.objects.select_related("branch", "product")
    user_branch = get_user_branch(request.user)
    if user_branch is not None:
        notifications = notifications.filter(branch=user_branch)
    return render(request, "inventory/notification_list.html", {"notifications": notifications})


# ------------------------------------------------------------------ Exports

@admin_required
def export_orders_csv(request):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="completed_orders.csv"'
    writer = csv.writer(response)
    writer.writerow(["Order ID", "Branch", "Customer Name", "Staff Member", "Date", "Products", "Total Amount"])
    orders = Order.objects.filter(status=Order.STATUS_COMPLETED).select_related("staff", "branch").prefetch_related("items__product")
    for order in orders:
        products_str = "; ".join(f"{item.product.name} x{item.quantity}" for item in order.items.all())
        writer.writerow([order.pk, order.branch.name, order.customer_name, order.staff.username, order.date, products_str, order.total_amount])
    return response

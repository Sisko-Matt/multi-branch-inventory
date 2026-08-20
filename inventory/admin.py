from django.contrib import admin
from .models import (
    Branch, StaffBranch, Category, Supplier, Product, BranchStock,
    Order, OrderItem, StockTransfer, AuditLog, Notification, PriceOverrideLog,
)

@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ("name", "location", "phone")

@admin.register(StaffBranch)
class StaffBranchAdmin(admin.ModelAdmin):
    list_display = ("user", "branch")

@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name",)

@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ("name", "phone_number", "email")

@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "supplier", "cost_price", "selling_price")

@admin.register(BranchStock)
class BranchStockAdmin(admin.ModelAdmin):
    list_display = ("branch", "product", "quantity", "low_stock_threshold", "is_low_stock")
    list_filter = ("branch",)

class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0

@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "branch", "customer_name", "staff", "date", "status", "total_amount")
    list_filter = ("branch", "status")
    inlines = [OrderItemInline]

@admin.register(StockTransfer)
class StockTransferAdmin(admin.ModelAdmin):
    list_display = ("id", "source_branch", "destination_branch", "product", "quantity", "status", "requested_by", "date")
    list_filter = ("status", "source_branch", "destination_branch")

@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "actor", "action", "description")
    list_filter = ("action",)

@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("branch", "product", "message", "created_at", "is_read")
    list_filter = ("branch", "is_read")

@admin.register(PriceOverrideLog)
class PriceOverrideLogAdmin(admin.ModelAdmin):
    list_display = ("product", "staff", "cost_price_at_override", "selling_price_at_override", "timestamp")

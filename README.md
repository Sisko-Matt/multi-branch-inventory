# Multi-Branch Inventory & Transfer System

A Django + MySQL application for a retail chain operating multiple
branches/warehouses, with stock tracked per branch, atomic inter-branch
stock transfers, branch-level data isolation for Sales Staff, an audit
trail, and low-stock notifications.

## Project Overview

Builds on the earlier Inventory & Sales Manager, with one structural
change running through everything: stock is no longer a property of a
Product, it's a property of a **(branch, product) pair**. A Sales Staff
user belongs to exactly one branch and can only see and act on that
branch's orders, stock, and transfers; Admins see and manage everything,
with an optional branch filter on the dashboard.

## Features

- **Branches** — name, location, phone.
- **Branch-level stock** — `BranchStock` (branch, product, quantity,
  low_stock_threshold), replacing the single `Product.quantity_in_stock`
  from the previous project.
- **Stock transfers** between branches — Pending → In Transit →
  Completed/Cancelled, with atomic, deadlock-safe stock movement on
  completion.
- **Branch-scoped access control** — enforced at the queryset level
  (`branch_scoped_queryset()`), not just hidden in templates.
- **Audit trail** — a generic `AuditLog` (via `GenericForeignKey`) that
  can point at any model, recording who did what, when, and to what.
- **Low-stock notifications** — a DB record plus a console/file-backend
  email whenever a branch's stock for a product drops below that row's
  threshold.
- **Branch-aware dashboard** — Sales Staff see their own branch; Admins
  see a global view with an optional `?branch=` filter, plus a date
  range filter.
- **13 automated tests** (6+ required) covering transfer success/
  failure, branch isolation, insufficient stock, notifications, and the
  admin dashboard filter.

## Technology Stack

Same as the previous project: **Django 4.2 LTS** (chosen for MariaDB
10.4 compatibility — see the Repair Tracker README for the fuller
version-compatibility reasoning), **PyMySQL** as a pure-Python MySQL
driver, **Bootstrap 5** templates, **gunicorn + whitenoise** for
production, no DRF/React/Vue/Docker/CI anywhere in this project.

## Project Structure

```
multi_branch_inventory/
├── manage.py
├── requirements.txt
├── README.md
├── multi_branch_inventory/      # project settings, urls, wsgi
├── templates/inventory/
└── inventory/
    ├── models.py                 # Branch, StaffBranch, BranchStock, Order,
    │                              # OrderItem, StockTransfer, AuditLog, Notification
    ├── decorators.py             # admin_required + branch_scoped_queryset (the real enforcement)
    ├── context_processors.py     # is_admin / user_branch for templates (UX only)
    ├── forms.py
    ├── views.py
    ├── tests.py
    └── management/commands/
        ├── setup_groups.py
        └── create_default_superuser.py
```

## Model Relationships

```
Branch  (1) ──── (many) BranchStock  (many) ──── (1) Product
Branch  (1) ──── (many) Order
Branch  (1) ──── (many) StockTransfer  [as source_branch]
Branch  (1) ──── (many) StockTransfer  [as destination_branch]
User → StaffBranch → Branch   (Sales Staff only; Admins have no row)
AuditLog → (any model)   [via GenericForeignKey]
```

## How Branch-Level Access Control Is Implemented

Two building blocks, used consistently everywhere:

1. **`get_user_branch(user)`** (in `models.py`) — the single source of
   truth for "what branch is this user restricted to." Returns `None`
   for Admins/superusers (meaning "unrestricted"), or the user's branch
   via their `StaffBranch` row for everyone else.

2. **`branch_scoped_queryset(request, queryset, branch_field="branch")`**
   (in `decorators.py`) — takes any queryset and returns it filtered to
   `get_user_branch(request.user)` if that's not `None`, otherwise
   returns it unfiltered. Every branch-sensitive list view
   (`order_list`, `stock_list`, and the transfer/order detail lookups)
   applies this **before** the template ever sees the data — it's a
   database-level `WHERE branch_id = ...` clause, not a post-hoc filter
   on rendered rows, and not something a person could bypass by editing
   the page.

   For single-object lookups (`order_detail`, `stock_adjust`), the same
   filtered queryset is passed into `get_object_or_404()` — so a Sales
   Staff user requesting another branch's object by ID gets a genuine
   404 (the object doesn't exist as far as their queryset is concerned),
   not a 403 after fetching it and checking. This is proven directly by
   `test_sales_staff_cannot_view_another_branchs_order_by_url` in
   `tests.py`.

   Transfers are a special case, since they touch *two* branches: a
   Sales Staff user can see a transfer if their branch is *either* the
   source or the destination (`Q(source_branch=...) | Q(destination_branch=...)`),
   since both branches have a legitimate reason to track it.

Admin-only management (products, categories, suppliers, branches) uses
the same `@admin_required` decorator from the previous project — a
real 403 if a non-admin navigates there directly, independent of
whatever the navbar shows them.

## How Stock Transfers Are Made Atomic

`StockTransfer.complete()` (in `models.py`) does everything inside one
`transaction.atomic()` block:

1. Gets or creates the `BranchStock` rows for (source, product) and
   (destination, product).
2. **Locks both rows with `select_for_update()`, always in a fixed order
   (sorted by primary key), regardless of which is source and which is
   destination.** This matters specifically for deadlock prevention: if
   Branch A → Branch B and Branch B → Branch A transfers were both being
   completed at the same moment, without a fixed lock order each
   transaction could lock one row and then block waiting for the other
   transaction's row — while it's doing the same in reverse. Locking in
   a consistent order (by pk, not by "source first") means both
   transactions always attempt to acquire locks in the same sequence,
   so one simply waits for the other to finish rather than the two
   deadlocking each other.
3. Checks the (now-locked, guaranteed up to date) source quantity
   against the requested amount — raises `ValidationError` and changes
   nothing if insufficient.
4. Deducts from source, adds to destination, both via `F()` expressions
   pushed down to the database.
5. Sets status to Completed.

If step 3 raises, steps 4-5 never run, and `transaction.atomic()` rolls
back anything already touched in that block — so a failed transfer
leaves both branches' stock completely unchanged, proven by
`test_insufficient_source_stock_prevents_transfer`.

Cancelling a Pending or In Transit transfer never touches stock at all,
since stock only moves at completion time — proven by
`test_cancelling_pending_transfer_does_not_touch_stock`.


## MySQL Database Setup

```sql
CREATE DATABASE multi_branch_inventory_db CHARACTER SET utf8mb4;
```

Same environment-variable configuration pattern as the previous two
projects (`DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`,
optional `DB_SSL_CA`). Strict SQL mode is enabled via `init_command` in
`settings.py`, which matters here specifically because `BranchStock`'s
CHECK constraint needs strict mode to actually reject out-of-range
values instead of MySQL/MariaDB silently clamping them — the exact issue
hit and fixed in the previous project's review round.

## Installation, Migrations, Superuser 

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py setup_groups
```

Add your superuser to the `Admin` group via `/admin/auth/user/`. To set
up a branch and a Sales Staff user for that branch:
```python
python manage.py shell
>>> from inventory.models import Branch, StaffBranch
>>> from django.contrib.auth.models import User, Group
>>> branch = Branch.objects.create(name="Nairobi", location="CBD", phone="0700111222")
>>> staff = User.objects.create_user("nairobi_staff", password="a-strong-password")
>>> staff.groups.add(Group.objects.get(name="Sales Staff"))
>>> StaffBranch.objects.create(user=staff, branch=branch)
```

## Running the Application / Tests

```bash
python manage.py runserver
python manage.py test inventory
```

## Live Demo

**Live URL:** [Open the live app](https://multi-branch-inventory-p12d.onrender.com)
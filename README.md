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

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .models import get_user_branch

ADMIN_GROUP_NAME = "Admin"
SALES_STAFF_GROUP_NAME = "Sales Staff"


def is_admin_user(user):
    return user.is_authenticated and (
        user.is_superuser or user.groups.filter(name=ADMIN_GROUP_NAME).exists()
    )


def admin_required(view_func):
    """Restricts a view to Admins only - used for branch/category/
    supplier/product management, same as the previous project."""

    @wraps(view_func)
    @login_required
    def wrapper(request, *args, **kwargs):
        if is_admin_user(request.user):
            return view_func(request, *args, **kwargs)
        raise PermissionDenied("This page is restricted to Admin users.")

    return wrapper


def branch_scoped_queryset(request, queryset, branch_field="branch"):
    """
    The core branch-isolation mechanism. Given any queryset, returns it
    filtered to the requesting user's branch if they're Sales Staff, or
    unfiltered if they're an Admin (get_user_branch() returns None for
    admins, and .filter(**{branch_field: None}) is deliberately NOT what
    happens here - see the branch is None check below).

    This is applied at the QUERYSET level, inside the view, before the
    template ever sees the data - not a template-level filter and not a
    post-hoc check on rendered rows. A Sales Staff user requesting
    another branch's object by ID (e.g. /orders/47/ where #47 belongs to
    a different branch) gets a 404 from get_object_or_404 on this same
    filtered queryset, not a 403 after the fact - the object simply
    doesn't exist as far as their queryset is concerned.
    """
    branch = get_user_branch(request.user)
    if branch is None:
        return queryset
    return queryset.filter(**{branch_field: branch})


def require_branch_access(request, obj_branch):
    """For the handful of places that fetch a single object first and
    then need to confirm the user is allowed to see it (rather than
    filtering a list), rather than trusting the URL. Raises 403 if a
    non-admin's branch doesn't match the object's branch."""
    branch = get_user_branch(request.user)
    if branch is not None and obj_branch != branch:
        raise PermissionDenied("This item does not belong to your branch.")

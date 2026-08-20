from .decorators import is_admin_user
from .models import get_user_branch


def role_context(request):
    if not request.user.is_authenticated:
        return {}
    return {
        "is_admin": is_admin_user(request.user),
        "user_branch": get_user_branch(request.user),
    }

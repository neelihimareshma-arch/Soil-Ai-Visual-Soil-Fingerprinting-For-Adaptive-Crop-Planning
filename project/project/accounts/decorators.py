from functools import wraps
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect


def farmer_required(view_func):
    """Allow Farmer users (and optionally direct admins away to adminpanel)."""
    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        if request.user.is_farmer_role:
            return view_func(request, *args, **kwargs)
        messages.warning(request, "This area is for Farmer accounts. Redirected to Admin Panel.")
        return redirect("adminpanel:dashboard")

    return _wrapped


def admin_required(view_func):
    """Restrict access strictly to Admin users."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            messages.info(request, "Please sign in with an Admin account.")
            return redirect("adminpanel:login")
        if not request.user.is_admin_role:
            messages.error(request, "Access denied: Admin privileges required.")
            return redirect("predictions:dashboard")
        return view_func(request, *args, **kwargs)

    return _wrapped

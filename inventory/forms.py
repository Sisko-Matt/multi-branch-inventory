from django import forms
from django.forms import inlineformset_factory

from .models import Branch, Category, Supplier, Product, Order, OrderItem, BranchStock, StockTransfer


class BranchForm(forms.ModelForm):
    class Meta:
        model = Branch
        fields = ["name", "location", "phone"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "location": forms.TextInput(attrs={"class": "form-control"}),
            "phone": forms.TextInput(attrs={"class": "form-control"}),
        }


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-control"})}


class SupplierForm(forms.ModelForm):
    class Meta:
        model = Supplier
        fields = ["name", "phone_number", "email", "address"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "phone_number": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "address": forms.TextInput(attrs={"class": "form-control"}),
        }


class ProductForm(forms.ModelForm):
    override_low_price = forms.BooleanField(
        required=False,
        label="I confirm this selling price is intentionally below cost price",
    )

    class Meta:
        model = Product
        fields = ["name", "category", "supplier", "cost_price", "selling_price"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "supplier": forms.Select(attrs={"class": "form-select"}),
            "cost_price": forms.NumberInput(attrs={"class": "form-control", "step": "0.01"}),
            "selling_price": forms.NumberInput(attrs={"class": "form-control", "step": "0.01"}),
        }

    def clean(self):
        cleaned_data = super().clean()
        cost_price = cleaned_data.get("cost_price")
        selling_price = cleaned_data.get("selling_price")
        override = cleaned_data.get("override_low_price")
        if (
            cost_price is not None and selling_price is not None
            and selling_price < cost_price and not override
        ):
            self.add_error(
                "selling_price",
                f"Selling price ({selling_price}) is below cost price "
                f"({cost_price}). Check the override box below if this is intentional.",
            )
        return cleaned_data

    @property
    def is_price_override(self):
        cost_price = self.cleaned_data.get("cost_price")
        selling_price = self.cleaned_data.get("selling_price")
        return cost_price is not None and selling_price is not None and selling_price < cost_price


class BranchStockCreateForm(forms.ModelForm):
    """Registers a brand-new (branch, product) stock row with its
    starting quantity and low-stock threshold - the piece that was
    missing entirely: BranchStockAdjustForm below only ever edits a row
    that already exists, and until now there was no path in the app
    that created the first one. Without this, a freshly-added product
    has stock nowhere, at any branch, and every order/transfer against
    it fails with 'insufficient stock' no matter what - not because
    stock ran out, but because the row itself was never created."""

    class Meta:
        model = BranchStock
        fields = ["branch", "product", "quantity", "low_stock_threshold"]
        widgets = {
            "branch": forms.Select(attrs={"class": "form-select"}),
            "product": forms.Select(attrs={"class": "form-select"}),
            "quantity": forms.NumberInput(attrs={"class": "form-control", "min": "0"}),
            "low_stock_threshold": forms.NumberInput(attrs={"class": "form-control", "min": "0"}),
        }

    def clean(self):
        cleaned_data = super().clean()
        branch = cleaned_data.get("branch")
        product = cleaned_data.get("product")
        if branch and product and BranchStock.objects.filter(branch=branch, product=product).exists():
            raise forms.ValidationError(
                f"{product.name} already has a stock entry at {branch.name} - "
                f"use Adjust on the Stock page to change its quantity instead."
            )
        return cleaned_data


class BranchStockAdjustForm(forms.Form):
    """Used for a manual stock adjustment (Admin correcting a count) -
    deliberately a plain Form, not a ModelForm bound to BranchStock,
    because 'set the quantity to X' is a user action, not a direct edit
    of the row - the view logs this as an audit event, which a bare
    ModelForm save wouldn't do on its own."""

    new_quantity = forms.IntegerField(min_value=0, widget=forms.NumberInput(attrs={"class": "form-control"}))
    reason = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Optional note, e.g. stocktake correction"}),
    )


class OrderForm(forms.ModelForm):
    class Meta:
        model = Order
        fields = ["customer_name", "customer_phone", "branch"]
        widgets = {
            "customer_name": forms.TextInput(attrs={"class": "form-control"}),
            "customer_phone": forms.TextInput(attrs={"class": "form-control"}),
            "branch": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, user_branch=None, is_admin=False, **kwargs):
        super().__init__(*args, **kwargs)
        # Sales Staff never pick a branch - the sale is always at their
        # own branch, set by the view, so the field is hidden entirely.
        # Only Admins (unrestricted to one branch) see it.
        if not is_admin:
            del self.fields["branch"]


class OrderItemForm(forms.ModelForm):
    class Meta:
        model = OrderItem
        fields = ["product", "quantity"]
        widgets = {
            "product": forms.Select(attrs={"class": "form-select"}),
            "quantity": forms.NumberInput(attrs={"class": "form-control", "min": "1"}),
        }

    def clean_quantity(self):
        quantity = self.cleaned_data.get("quantity")
        if quantity is not None and quantity <= 0:
            raise forms.ValidationError("Quantity must be greater than zero.")
        return quantity


OrderItemFormSet = inlineformset_factory(
    Order, OrderItem, form=OrderItemForm, extra=3, can_delete=True,
)


class StockTransferForm(forms.ModelForm):
    class Meta:
        model = StockTransfer
        fields = ["source_branch", "destination_branch", "product", "quantity"]
        widgets = {
            "source_branch": forms.Select(attrs={"class": "form-select"}),
            "destination_branch": forms.Select(attrs={"class": "form-select"}),
            "product": forms.Select(attrs={"class": "form-select"}),
            "quantity": forms.NumberInput(attrs={"class": "form-control", "min": "1"}),
        }

    def __init__(self, *args, user_branch=None, is_admin=False, **kwargs):
        super().__init__(*args, **kwargs)
        # Sales Staff can only request transfers touching their own
        # branch - matches the restriction that already applied to
        # completing/cancelling a transfer, just missing at creation
        # time until now.
        self._user_branch = user_branch
        self._is_admin = is_admin
        if not is_admin and user_branch is not None:
            self.fields["source_branch"].initial = user_branch

    def clean(self):
        cleaned_data = super().clean()
        source = cleaned_data.get("source_branch")
        destination = cleaned_data.get("destination_branch")
        if source and destination and source == destination:
            self.add_error("destination_branch", "Source and destination branch cannot be the same.")
        quantity = cleaned_data.get("quantity")
        if quantity is not None and quantity <= 0:
            self.add_error("quantity", "Quantity must be greater than zero.")
        if not self._is_admin and self._user_branch is not None and source and destination:
            if self._user_branch.pk not in (source.pk, destination.pk):
                raise forms.ValidationError(
                    "You can only request transfers where your own branch is the source or destination."
                )
        return cleaned_data


class SalesStaffCreateForm(forms.Form):
    """In-app equivalent of what previously required going into Django
    admin twice (create the User, then separately add them to the
    'Sales Staff' group and create a StaffBranch row) - one form that
    does all three, so an Admin can onboard a Sales Staff member without
    needing to know Django admin exists."""

    username = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"class": "form-control"}))
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={"class": "form-control"}),
        min_length=8,
        help_text="At least 8 characters.",
    )
    branch = forms.ModelChoiceField(queryset=Branch.objects.all(), widget=forms.Select(attrs={"class": "form-select"}))

    def clean_username(self):
        from django.contrib.auth import get_user_model
        username = self.cleaned_data["username"].strip()
        User = get_user_model()
        if User.objects.filter(username=username).exists():
            raise forms.ValidationError("A user with this username already exists.")
        return username

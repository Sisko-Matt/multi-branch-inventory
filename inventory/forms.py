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
        fields = ["customer_name", "customer_phone"]
        widgets = {
            "customer_name": forms.TextInput(attrs={"class": "form-control"}),
            "customer_phone": forms.TextInput(attrs={"class": "form-control"}),
        }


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

    def clean(self):
        cleaned_data = super().clean()
        source = cleaned_data.get("source_branch")
        destination = cleaned_data.get("destination_branch")
        if source and destination and source == destination:
            self.add_error("destination_branch", "Source and destination branch cannot be the same.")
        quantity = cleaned_data.get("quantity")
        if quantity is not None and quantity <= 0:
            self.add_error("quantity", "Quantity must be greater than zero.")
        return cleaned_data

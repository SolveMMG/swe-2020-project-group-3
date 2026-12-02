"""Payment and extra-charge forms."""

from decimal import Decimal

from django import forms

from accounts.forms import BootstrapFormMixin
from billing.models import InvoiceItem, Payment


class PaymentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Payment
        fields = ["amount", "method", "reference"]
        help_texts = {
            "reference": "M-Pesa confirmation code, card authorisation number, etc.",
        }

    def __init__(self, *args, invoice=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.invoice = invoice
        if invoice is not None and not self.is_bound:
            self.fields["amount"].initial = invoice.balance
            self.fields["amount"].help_text = f"Outstanding balance: {invoice.balance}"

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount <= Decimal("0"):
            raise forms.ValidationError("A payment must be more than zero.")
        if self.invoice is not None and amount > self.invoice.balance:
            raise forms.ValidationError(
                f"That is more than the outstanding balance of {self.invoice.balance}."
            )
        return amount

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("method") == Payment.Method.MPESA and not cleaned.get("reference"):
            self.add_error("reference", "Enter the M-Pesa confirmation code.")
        return cleaned


class InvoiceItemForm(BootstrapFormMixin, forms.ModelForm):
    """Add an extra charge to an open invoice."""

    class Meta:
        model = InvoiceItem
        fields = ["category", "description", "quantity", "unit_price"]

    def clean_quantity(self):
        quantity = self.cleaned_data["quantity"]
        if quantity <= 0:
            raise forms.ValidationError("Quantity must be more than zero.")
        return quantity

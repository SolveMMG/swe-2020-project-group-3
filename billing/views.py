"""Invoices, payments and the printable bill."""

from datetime import date

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from accounts.permissions import any_staff_required, front_desk_required
from billing.forms import InvoiceItemForm, PaymentForm
from billing.models import Invoice


@any_staff_required
def invoice_list(request):
    invoices = Invoice.objects.select_related(
        "reservation", "reservation__guest"
    ).prefetch_related("items", "payments")

    status = request.GET.get("status", "")
    search = request.GET.get("q", "").strip()
    if status:
        invoices = invoices.filter(status=status)
    if search:
        invoices = invoices.filter(
            Q(number__icontains=search)
            | Q(reservation__reference__icontains=search)
            | Q(reservation__guest__last_name__icontains=search)
        )

    # Outstanding totals are computed in Python because the invoice total is a
    # derived value (items + tax - payments) rather than a stored column.
    outstanding = sum(
        (inv.balance for inv in Invoice.objects.exclude(status=Invoice.Status.VOID)),
        start=0,
    )

    page = Paginator(invoices, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "billing/invoice_list.html",
        {
            "page_obj": page,
            "invoices": page.object_list,
            "statuses": Invoice.Status.choices,
            "selected_status": status,
            "search": search,
            "outstanding": outstanding,
        },
    )


@any_staff_required
def invoice_detail(request, pk: int):
    invoice = get_object_or_404(
        Invoice.objects.select_related("reservation", "reservation__guest"), pk=pk
    )
    return render(
        request,
        "billing/invoice_detail.html",
        {
            "invoice": invoice,
            "payment_form": PaymentForm(invoice=invoice),
            "item_form": InvoiceItemForm(),
        },
    )


@any_staff_required
def invoice_print(request, pk: int):
    """Printable version: no sidebar, no buttons."""
    invoice = get_object_or_404(
        Invoice.objects.select_related("reservation", "reservation__guest"), pk=pk
    )
    return render(
        request, "billing/invoice_print.html", {"invoice": invoice, "today": date.today()}
    )


@front_desk_required
def payment_create(request, pk: int):
    invoice = get_object_or_404(Invoice, pk=pk)

    if request.method != "POST":
        return redirect("billing:invoice_detail", pk=pk)

    form = PaymentForm(request.POST, invoice=invoice)
    if form.is_valid():
        payment = form.save(commit=False)
        payment.invoice = invoice
        payment.received_by = request.user
        payment.save()
        invoice.refresh_status()
        messages.success(
            request,
            f"{payment.get_method_display()} payment of {payment.amount} recorded. "
            f"Balance now {invoice.balance}.",
        )
        return redirect("billing:invoice_detail", pk=pk)

    return render(
        request,
        "billing/invoice_detail.html",
        {"invoice": invoice, "payment_form": form, "item_form": InvoiceItemForm()},
    )


@front_desk_required
def invoice_item_create(request, pk: int):
    invoice = get_object_or_404(Invoice, pk=pk)

    if request.method != "POST":
        return redirect("billing:invoice_detail", pk=pk)

    if invoice.status == Invoice.Status.PAID:
        messages.error(
            request, "That invoice is already settled; extras cannot be added."
        )
        return redirect("billing:invoice_detail", pk=pk)

    form = InvoiceItemForm(request.POST)
    if form.is_valid():
        item = form.save(commit=False)
        item.invoice = invoice
        item.save()
        invoice.refresh_status()
        messages.success(request, f"Added '{item.description}' to {invoice.number}.")
        return redirect("billing:invoice_detail", pk=pk)

    return render(
        request,
        "billing/invoice_detail.html",
        {"invoice": invoice, "payment_form": PaymentForm(invoice=invoice), "item_form": form},
    )

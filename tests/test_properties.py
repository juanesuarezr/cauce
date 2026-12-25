"""Rules that must hold for any amount, not only for the examples."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest
from core.context import acting
from core.errors import DomainError
from core.money import money, split_exact
from django.db import transaction
from django.db.models import Sum
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

D = Decimal
LIMIT = D("99999999999999.99")
amounts = st.decimals(min_value=D("0.01"), max_value=LIMIT, places=2)
small = st.decimals(min_value=D("0.01"), max_value=D("90000000"), places=2)
FAST = settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
DAY = date(2026, 12, 10)


class Undo(Exception):
    """Leaves no trace, so every example starts from the same books."""


def isolated(practice, owner, body):
    with acting(org=practice, user=owner), pytest.raises(Undo), transaction.atomic():
        body()
        raise Undo


@given(st.decimals(min_value=-LIMIT, max_value=LIMIT, places=6))
def test_rounding_is_half_up_and_never_float(value):
    assert money(value) == value.quantize(D("0.01"), ROUND_HALF_UP)
    with pytest.raises(TypeError):
        money(1.5)


@given(
    st.decimals(min_value=-LIMIT, max_value=LIMIT, places=2),
    st.lists(st.integers(0, 10_000), min_size=1, max_size=40).filter(any),
)
def test_sharing_a_cost_conserves_every_cent(total, weights):
    shares = split_exact(total, weights)
    assert sum(shares) == total
    assert all(s == 0 for s, w in zip(shares, weights, strict=True) if not w)


@FAST
@given(
    st.lists(
        st.tuples(st.sampled_from(["bank_fees", "admin_services", "customers", "suppliers"]), amounts),
        min_size=1,
        max_size=8,
    )
)
def test_any_entry_balances_and_its_reversal_cancels_it(practice, owner, rows):
    from modules.ledger.models import JournalLine
    from modules.ledger.services import Cr, Dr, balance, post, reverse

    def body():
        before = {k: balance(practice, k) for k, _ in rows}
        entry = post(
            practice, DAY, "Propiedad", [*(Dr(k, a) for k, a in rows), Cr("customer_advances", sum(a for _, a in rows))]
        )
        sums = JournalLine.objects.filter(entry=entry).aggregate(d=Sum("debit"), c=Sum("credit"))
        assert sums["d"] == sums["c"]
        reverse(entry, DAY, "Propiedad")
        assert {k: balance(practice, k) for k, _ in rows} == before

    isolated(practice, owner, body)


@FAST
@given(amounts, st.decimals(min_value=D("0.01"), max_value=D("1000"), places=2))
def test_an_unbalanced_entry_never_enters_the_books(practice, owner, amount, gap):
    from modules.ledger.models import JournalEntry
    from modules.ledger.services import Cr, Dr, post

    def body():
        before = JournalEntry.objects.count()
        with pytest.raises(DomainError):
            post(practice, DAY, "Propiedad", [Dr("customers", amount + gap), Cr("suppliers", amount)])
        assert JournalEntry.objects.count() == before

    isolated(practice, owner, body)


@FAST
@given(st.lists(small, min_size=1, max_size=6), st.data())
def test_partial_payments_in_any_order_settle_exactly_once(practice, owner, parts, data):
    """Several deposits, applied in any order, close the invoice to the cent and undoing them reopens it."""
    from modules.finance.models import BankAccount, BankLine, Invoice, Party, Statement
    from modules.finance.services import post_invoice, set_lines, settle, settlement_preview, undo_settlement
    from modules.ledger.services import balance

    order = data.draw(st.permutations(range(len(parts))))

    def body():
        party = Party.objects.create(org=practice, name="Cliente de propiedad", nit="800123123", is_customer=True)
        inv = Invoice.objects.create(
            org=practice,
            party=party,
            number="PROP-1",
            date=DAY,
            due_date=DAY,
            operation_date=DAY,
            municipality="Valle Verde",
            vat_basis="No aplica en esta prueba",
        )
        set_lines(inv, [{"description": "Servicio", "quantity": D(1), "unit_price": sum(parts), "vat_rate": D(0)}])
        Invoice.objects.filter(pk=inv.pk).update(prep_status="issued")
        inv.refresh_from_db()
        post_invoice(inv)
        account = BankAccount.objects.filter(org=practice, name="Cuenta principal").get()
        st_ = Statement.objects.create(
            org=practice, bank_account=account, start=DAY, end=DAY, opening=0, closing=sum(parts)
        )
        lines = [
            BankLine.objects.create(
                org=practice,
                bank_account=account,
                statement=st_,
                date=DAY,
                description=f"Abono {i}",
                amount=a,
                fingerprint=f"p{i}",
            )
            for i, a in enumerate(parts)
        ]
        done, paid = [], D(0)
        for i in order:
            inv.refresh_from_db()
            cash = [{"kind": "cash", "amount": parts[i], "source_id": lines[i].pk}]
            done.append(settle(inv, cash, DAY))
            paid += parts[i]
            inv.refresh_from_db()
            assert inv.balance == sum(parts) - paid
            assert balance(practice, "customers", party=party) == inv.balance
            lines[i].refresh_from_db()
            if inv.balance:  # the same deposit cannot pay twice
                assert settlement_preview(inv, cash)["errors"]
        assert inv.balance == 0
        for s in done:
            undo_settlement(s, "Propiedad")
        inv.refresh_from_db()
        assert inv.balance == sum(parts)
        assert balance(practice, "customers", party=party) == sum(parts)

    isolated(practice, owner, body)


@given(st.integers(1, 10**9), st.sampled_from(["", " ", ".", "-"]))
def test_the_same_invoice_is_recognized_however_it_is_written(number, sep):
    from modules.files.services import semantic_key

    text = f"FE{sep}{number}"
    assert semantic_key("invoice", "901.555.210-3", text.lower()) == semantic_key("invoice", "901555210", f"FE{number}")

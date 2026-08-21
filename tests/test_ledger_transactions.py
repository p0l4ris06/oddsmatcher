"""Tests for ledger transaction operations."""

import pytest
from core.ledger import LedgerDB


class TestLedgerTransactions:
    """Test deposit, withdrawal, and transaction logging."""

    def test_deposit_increases_balance(self, tmp_path):
        """Test that deposit increases cleared_balance."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main", cleared_balance=100.0)

        txn = db.deposit(account.id, 50.0, "Test deposit")

        assert txn.txn_type == "deposit"
        assert txn.amount == 50.0
        assert txn.balance_after == 150.0
        assert txn.reference_id is None
        assert txn.description == "Test deposit"

        updated = db.get_account(account.id)
        assert updated.cleared_balance == 150.0

        db.close()

    def test_withdrawal_decreases_balance(self, tmp_path):
        """Test that withdrawal decreases cleared_balance."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main", cleared_balance=100.0)

        txn = db.withdraw(account.id, 30.0, "Test withdrawal")

        assert txn.txn_type == "withdrawal"
        assert txn.amount == -30.0  # negative for debit
        assert txn.balance_after == 70.0
        assert txn.description == "Test withdrawal"

        updated = db.get_account(account.id)
        assert updated.cleared_balance == 70.0

        db.close()

    def test_withdrawal_insufficient_funds(self, tmp_path):
        """Test that withdrawal fails with insufficient funds."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main", cleared_balance=50.0)

        with pytest.raises(ValueError, match="Insufficient funds"):
            db.withdraw(account.id, 100.0)

        # Balance unchanged
        updated = db.get_account(account.id)
        assert updated.cleared_balance == 50.0

        db.close()

    def test_transaction_logged(self, tmp_path):
        """Test that transactions are logged and retrievable."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main", cleared_balance=100.0)

        db.deposit(account.id, 50.0, "Deposit 1")
        db.withdraw(account.id, 20.0, "Withdrawal 1")
        db.deposit(account.id, 10.0, "Deposit 2")

        transactions = db.get_transactions(account.id)

        assert len(transactions) == 3
        # Most recent first
        assert transactions[0].description == "Deposit 2"
        assert transactions[1].description == "Withdrawal 1"
        assert transactions[2].description == "Deposit 1"

        db.close()

    def test_balance_after_consistent(self, tmp_path):
        """Test that balance_after in transactions matches account balance."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main", cleared_balance=100.0)

        txn1 = db.deposit(account.id, 50.0)
        assert txn1.balance_after == 150.0

        txn2 = db.withdraw(account.id, 30.0)
        assert txn2.balance_after == 120.0

        txn3 = db.deposit(account.id, 10.0)
        assert txn3.balance_after == 130.0

        # Verify final account balance
        final = db.get_account(account.id)
        assert final.cleared_balance == 130.0

        db.close()

    def test_add_transaction_direct(self, tmp_path):
        """Test adding a transaction directly (for bet-related txns)."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main", cleared_balance=100.0)

        txn = db.add_transaction(
            account_id=account.id,
            txn_type="back_bet",
            amount=-10.0,
            balance_after=90.0,
            reference_id="bet-123",
            description="Back bet on Match",
        )

        assert txn.txn_type == "back_bet"
        assert txn.amount == -10.0
        assert txn.balance_after == 90.0
        assert txn.reference_id == "bet-123"
        assert txn.description == "Back bet on Match"

        transactions = db.get_transactions(account.id)
        assert len(transactions) == 1
        assert transactions[0].txn_type == "back_bet"

        db.close()

    def test_deposit_creates_ledger_entry(self, tmp_path):
        """Test that deposit creates a ledger entry with credit type."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main", cleared_balance=100.0, pending_exposure=10.0)

        db.deposit(account.id, 50.0, "Test deposit")

        entries = db.get_ledger_entries(account.id)
        assert len(entries) == 1
        entry = entries[0]
        assert entry.entry_type == "credit"
        assert entry.amount == 50.0
        assert entry.running_balance == 150.0
        assert entry.running_exposure == 10.0
        assert entry.description == "Test deposit"

        db.close()

    def test_withdrawal_creates_ledger_entry(self, tmp_path):
        """Test that withdrawal creates a ledger entry with debit type."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main", cleared_balance=100.0, pending_exposure=10.0)

        db.withdraw(account.id, 30.0, "Test withdrawal")

        entries = db.get_ledger_entries(account.id)
        assert len(entries) == 1
        entry = entries[0]
        assert entry.entry_type == "debit"
        assert entry.amount == -30.0
        assert entry.running_balance == 70.0
        assert entry.running_exposure == 10.0

        db.close()

    def test_get_transactions_limit(self, tmp_path):
        """Test that get_transactions respects the limit parameter."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main")

        for i in range(15):
            db.deposit(account.id, 10.0, f"Deposit {i}")

        # Default limit 100
        txns = db.get_transactions(account.id)
        assert len(txns) == 15

        # Limit 5
        txns = db.get_transactions(account.id, limit=5)
        assert len(txns) == 5

        db.close()

    def test_get_ledger_entries_limit(self, tmp_path):
        """Test that get_ledger_entries respects the limit parameter."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main")

        for i in range(15):
            db.deposit(account.id, 10.0)

        entries = db.get_ledger_entries(account.id, limit=5)
        assert len(entries) == 5

        db.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
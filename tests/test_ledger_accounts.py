"""Tests for ledger account CRUD operations."""

import pytest
from core.ledger import LedgerDB


class TestLedgerAccounts:
    """Test account creation, retrieval, and constraints."""

    def test_create_account(self, tmp_path):
        """Test creating a new account."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main Account")

        assert account.id is not None
        assert account.provider_name == "Betfair"
        assert account.provider_type == "exchange"
        assert account.account_name == "Main Account"
        assert account.currency == "GBP"
        assert account.cleared_balance == 0.0
        assert account.pending_exposure == 0.0
        assert account.updated_at is not None

        db.close()

    def test_create_account_with_custom_values(self, tmp_path):
        """Test creating an account with custom balance and currency."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account(
            "Ladbrokes",
            "bookmaker",
            "VIP Account",
            currency="EUR",
            cleared_balance=500.0,
            pending_exposure=50.0,
        )

        assert account.currency == "EUR"
        assert account.cleared_balance == 500.0
        assert account.pending_exposure == 50.0

        db.close()

    def test_get_account(self, tmp_path):
        """Test retrieving an account by ID."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        created = db.create_account("Betfair", "exchange", "Main")
        fetched = db.get_account(created.id)

        assert fetched is not None
        assert fetched.id == created.id
        assert fetched.provider_name == created.provider_name
        assert fetched.account_name == created.account_name
        assert fetched.cleared_balance == created.cleared_balance
        assert fetched.pending_exposure == created.pending_exposure

        db.close()

    def test_get_account_not_found(self, tmp_path):
        """Test retrieving a non-existent account returns None."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.get_account(999)
        assert account is None

        db.close()

    def test_get_account_by_provider(self, tmp_path):
        """Test retrieving an account by provider name and account name."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        created = db.create_account("Smarkets", "exchange", "Primary")
        fetched = db.get_account_by_provider("Smarkets", "Primary")

        assert fetched is not None
        assert fetched.id == created.id

        # Non-existent
        assert db.get_account_by_provider("Smarkets", "NonExistent") is None
        assert db.get_account_by_provider("NonExistent", "Primary") is None

        db.close()

    def test_unique_provider_account(self, tmp_path):
        """Test that (provider_name, account_name) must be unique."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        db.create_account("Betfair", "exchange", "Main")

        # Same provider and account name should fail
        with pytest.raises(Exception) as exc_info:
            db.create_account("Betfair", "exchange", "Main")
        assert "UNIQUE constraint failed" in str(exc_info.value) or "integrity" in str(exc_info.value).lower()

        # Different account name should succeed
        account2 = db.create_account("Betfair", "exchange", "Secondary")
        assert account2.account_name == "Secondary"

        # Different provider should succeed
        account3 = db.create_account("Smarkets", "exchange", "Main")
        assert account3.provider_name == "Smarkets"

        db.close()

    def test_balance_defaults(self, tmp_path):
        """Test that balance fields default to zero."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Test", "bookmaker", "Default")

        assert account.cleared_balance == 0.0
        assert account.pending_exposure == 0.0
        assert account.currency == "GBP"  # default currency

        db.close()

    def test_list_accounts(self, tmp_path):
        """Test listing all accounts."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        db.create_account("Betfair", "exchange", "Main")
        db.create_account("Ladbrokes", "bookmaker", "Main")
        db.create_account("Smarkets", "exchange", "VIP")

        accounts = db.list_accounts()

        assert len(accounts) == 3
        provider_names = [a.provider_name for a in accounts]
        assert "Betfair" in provider_names
        assert "Ladbrokes" in provider_names
        assert "Smarkets" in provider_names

        db.close()

    def test_update_account_balance(self, tmp_path):
        """Test updating account balances atomically."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        account = db.create_account("Betfair", "exchange", "Main", cleared_balance=100.0, pending_exposure=10.0)

        db.update_account_balance(account.id, 200.0, 20.0)

        updated = db.get_account(account.id)
        assert updated.cleared_balance == 200.0
        assert updated.pending_exposure == 20.0

        db.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
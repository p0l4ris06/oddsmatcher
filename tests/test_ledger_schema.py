"""Tests for ledger schema creation and database setup."""

import pytest
import sqlite3
from pathlib import Path

from core.ledger import LedgerDB


class TestLedgerSchema:
    """Test that the schema creates all required tables and constraints."""

    def test_schema_creates_all_tables(self, tmp_path):
        """Test that all four tables are created."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row

        # Check accounts table
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        table_names = [t["name"] for t in tables]
        assert "accounts" in table_names
        assert "transactions" in table_names
        assert "bets" in table_names
        assert "ledger_entries" in table_names

        # Check accounts columns
        accounts_cols = conn.execute("PRAGMA table_info(accounts)").fetchall()
        accounts_col_names = [c["name"] for c in accounts_cols]
        assert "id" in accounts_col_names
        assert "provider_name" in accounts_col_names
        assert "provider_type" in accounts_col_names
        assert "account_name" in accounts_col_names
        assert "currency" in accounts_col_names
        assert "cleared_balance" in accounts_col_names
        assert "pending_exposure" in accounts_col_names
        assert "updated_at" in accounts_col_names

        # Check transactions columns
        txn_cols = conn.execute("PRAGMA table_info(transactions)").fetchall()
        txn_col_names = [c["name"] for c in txn_cols]
        assert "id" in txn_col_names
        assert "account_id" in txn_col_names
        assert "txn_type" in txn_col_names
        assert "amount" in txn_col_names
        assert "balance_after" in txn_col_names
        assert "reference_id" in txn_col_names
        assert "description" in txn_col_names
        assert "created_at" in txn_col_names

        # Check bets columns
        bets_cols = conn.execute("PRAGMA table_info(bets)").fetchall()
        bets_col_names = [c["name"] for c in bets_cols]
        assert "id" in bets_col_names
        assert "opportunity_id" in bets_col_names
        assert "event_name" in bets_col_names
        assert "selection_name" in bets_col_names
        assert "sport_key" in bets_col_names
        assert "start_time" in bets_col_names
        assert "bookmaker_account_id" in bets_col_names
        assert "bookmaker_name" in bets_col_names
        assert "back_odds" in bets_col_names
        assert "back_stake" in bets_col_names
        assert "back_bet_id" in bets_col_names
        assert "back_status" in bets_col_names
        assert "exchange_account_id" in bets_col_names
        assert "exchange_name" in bets_col_names
        assert "lay_odds" in bets_col_names
        assert "lay_stake" in bets_col_names
        assert "liability" in bets_col_names
        assert "lay_bet_id" in bets_col_names
        assert "lay_status" in bets_col_names
        assert "mode" in bets_col_names
        assert "rating_percentage" in bets_col_names
        assert "commission" in bets_col_names
        assert "projected_profit" in bets_col_names
        assert "placed_at" in bets_col_names
        assert "settled_at" in bets_col_names
        assert "settled_profit" in bets_col_names

        # Check ledger_entries columns
        ledger_cols = conn.execute("PRAGMA table_info(ledger_entries)").fetchall()
        ledger_col_names = [c["name"] for c in ledger_cols]
        assert "id" in ledger_col_names
        assert "account_id" in ledger_col_names
        assert "bet_id" in ledger_col_names
        assert "txn_id" in ledger_col_names
        assert "entry_type" in ledger_col_names
        assert "amount" in ledger_col_names
        assert "running_balance" in ledger_col_names
        assert "running_exposure" in ledger_col_names
        assert "description" in ledger_col_names
        assert "created_at" in ledger_col_names

        conn.close()
        db.close()

    def test_wal_mode_enabled(self, tmp_path):
        """Test that WAL mode is enabled on connections."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        conn = db._get_connection()
        result = conn.execute("PRAGMA journal_mode").fetchone()
        assert result[0].upper() == "WAL"

        db.close()

    def test_foreign_keys_enforced(self, tmp_path):
        """Test that foreign key constraints are enforced."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        conn = db._get_connection()
        # Foreign keys should be ON
        result = conn.execute("PRAGMA foreign_keys").fetchone()
        assert result[0] == 1

        # Try to insert a transaction with invalid account_id - should fail
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO transactions (account_id, txn_type, amount, balance_after) VALUES (999, 'deposit', 100, 100)"
            )
            conn.commit()

        db.close()

    def test_unique_constraint_on_accounts(self, tmp_path):
        """Test unique constraint on (provider_name, account_name)."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        # Create first account
        db.create_account("Betfair", "exchange", "Main")

        # Try to create duplicate - should fail
        with pytest.raises(sqlite3.IntegrityError):
            db.create_account("Betfair", "exchange", "Main")

        db.close()

    def test_unique_constraint_on_bets_opportunity_id(self, tmp_path):
        """Test unique constraint on bets.opportunity_id."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        # Create accounts first
        bookmaker = db.create_account("Ladbrokes", "bookmaker", "Main")
        exchange = db.create_account("Betfair", "exchange", "Main")

        from core.ledger import Bet
        from datetime import datetime, timezone

        bet1 = Bet(
            id=0,  # will be assigned
            opportunity_id="opp-123",
            event_name="Test Event",
            selection_name="Test Selection",
            sport_key="tennis",
            start_time=datetime.now(timezone.utc),
            bookmaker_account_id=bookmaker.id,
            bookmaker_name="Ladbrokes",
            back_odds=2.0,
            back_stake=10.0,
            back_bet_id=None,
            back_status="pending",
            exchange_account_id=exchange.id,
            exchange_name="Betfair",
            lay_odds=2.1,
            lay_stake=9.5,
            liability=10.45,
            lay_bet_id=None,
            lay_status="pending",
            mode="qualifying",
            rating_percentage=95.0,
            commission=0.05,
            projected_profit=0.5,
            placed_at=datetime.now(timezone.utc),
            settled_at=None,
            settled_profit=None,
        )
        db.create_bet(bet1)

        # Try to create another bet with same opportunity_id - should fail
        bet2 = Bet(
            id=0,
            opportunity_id="opp-123",  # duplicate
            event_name="Test Event 2",
            selection_name="Test Selection 2",
            sport_key="tennis",
            start_time=datetime.now(timezone.utc),
            bookmaker_account_id=bookmaker.id,
            bookmaker_name="Ladbrokes",
            back_odds=2.0,
            back_stake=10.0,
            back_bet_id=None,
            back_status="pending",
            exchange_account_id=exchange.id,
            exchange_name="Betfair",
            lay_odds=2.1,
            lay_stake=9.5,
            liability=10.45,
            lay_bet_id=None,
            lay_status="pending",
            mode="qualifying",
            rating_percentage=95.0,
            commission=0.05,
            projected_profit=0.5,
            placed_at=datetime.now(timezone.utc),
            settled_at=None,
            settled_profit=None,
        )
        with pytest.raises(sqlite3.IntegrityError):
            db.create_bet(bet2)

        db.close()

    def test_indexes_exist(self, tmp_path):
        """Test that expected indexes are created."""
        db_path = tmp_path / "test_ledger.sqlite"
        db = LedgerDB(db_path)

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        indexes = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        index_names = [i["name"] for i in indexes]

        assert "idx_transactions_account" in index_names
        assert "idx_bets_status" in index_names
        assert "idx_bets_event" in index_names
        assert "idx_ledger_account" in index_names

        conn.close()
        db.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
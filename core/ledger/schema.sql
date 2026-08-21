-- /home/Polaris/Coding/OddsMatcher/oddsmatcher/core/ledger/schema.sql

-- Accounts table: one row per bookmaker/exchange
CREATE TABLE accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_name TEXT NOT NULL,           -- 'Betfair', 'Ladbrokes', 'Smarkets', etc.
    provider_type TEXT NOT NULL,           -- 'exchange' | 'bookmaker'
    account_name TEXT NOT NULL,            -- user-friendly label (e.g. 'Betfair Main')
    currency TEXT DEFAULT 'GBP',
    cleared_balance REAL DEFAULT 0.0,      -- cash available for new bets
    pending_exposure REAL DEFAULT 0.0,     -- sum of liability on unsettled lay bets
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(provider_name, account_name)
);

-- Transactions: every movement of money
CREATE TABLE transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    txn_type TEXT NOT NULL,                -- 'deposit' | 'withdrawal' | 'back_bet' | 'lay_bet' | 'settlement' | 'void' | 'fee' | 'commission'
    amount REAL NOT NULL,                  -- positive = credit to account, negative = debit
    balance_after REAL NOT NULL,           -- cleared_balance after this txn
    reference_id TEXT,                     -- bet_id for bet-related txns, or external ref
    description TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_transactions_account ON transactions(account_id, created_at DESC);

-- Bets: each matched-bet position (back + lay pair)
CREATE TABLE bets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id TEXT NOT NULL,          -- hash/uuid from matcher for dedup
    event_name TEXT NOT NULL,
    selection_name TEXT NOT NULL,
    sport_key TEXT,
    start_time TIMESTAMP,

    -- Back leg (bookmaker)
    bookmaker_account_id INTEGER NOT NULL REFERENCES accounts(id),
    bookmaker_name TEXT NOT NULL,
    back_odds REAL NOT NULL,
    back_stake REAL NOT NULL,
    back_bet_id TEXT,                      -- bookmaker's bet reference
    back_status TEXT DEFAULT 'pending',    -- 'pending' | 'won' | 'lost' | 'void'

    -- Lay leg (exchange)
    exchange_account_id INTEGER NOT NULL REFERENCES accounts(id),
    exchange_name TEXT NOT NULL,
    lay_odds REAL NOT NULL,
    lay_stake REAL NOT NULL,
    liability REAL NOT NULL,
    lay_bet_id TEXT,                       -- Betfair bet ID
    lay_status TEXT DEFAULT 'pending',     -- 'pending' | 'matched' | 'unmatched' | 'cancelled' | 'won' | 'lost' | 'void'

    -- Calculated
    mode TEXT NOT NULL,                    -- 'qualifying' | 'free_bet_snr'
    rating_percentage REAL NOT NULL,
    commission REAL NOT NULL,
    projected_profit REAL NOT NULL,

    -- Lifecycle
    placed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    settled_at TIMESTAMP,
    settled_profit REAL,                   -- actual P&L after settlement

    UNIQUE(opportunity_id)
);
CREATE INDEX idx_bets_status ON bets(back_status, lay_status);
CREATE INDEX idx_bets_event ON bets(event_name, start_time);

-- Ledger entries: immutable audit trail per account
CREATE TABLE ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    bet_id INTEGER REFERENCES bets(id),
    txn_id INTEGER REFERENCES transactions(id),
    entry_type TEXT NOT NULL,              -- 'credit' | 'debit' | 'reservation' | 'release'
    amount REAL NOT NULL,
    running_balance REAL NOT NULL,         -- cleared_balance after entry
    running_exposure REAL NOT NULL,        -- pending_exposure after entry
    description TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_ledger_account ON ledger_entries(account_id, created_at DESC);
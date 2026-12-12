-- Role settings (KTD2), applied as the superuser: a non-superuser cannot `ALTER ROLE other SET` on PostgreSQL 16+.
-- Privileges are the guarantee that diff_reader cannot write; default_transaction_read_only is defence in depth only,
-- because any role may begin a read-write transaction.
\set ON_ERROR_STOP on
ALTER ROLE diff_reader SET default_transaction_read_only = on;
ALTER ROLE diff_reader SET statement_timeout = '900s';
ALTER ROLE diff_reader SET lock_timeout = '10s';
ALTER ROLE diff_reader SET idle_in_transaction_session_timeout = '300s';
ALTER ROLE fixture_loader SET statement_timeout = '900s';
ALTER ROLE fixture_loader SET lock_timeout = '10s';
ALTER ROLE fixture_loader SET idle_in_transaction_session_timeout = '300s';

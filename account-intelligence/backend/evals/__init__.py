"""Evals run against a throwaway in-memory A2 database and the checked-in A1 snapshot,
so results never depend on a developer's local data."""
import os

os.environ.setdefault("ACCOUNT_DB_PATH", ":memory:")
os.environ.setdefault("A1_DB_PATH", "/nonexistent/a1.sqlite")
if not os.environ.get("CONTACTS_HASH_KEY"):
    import secrets

    os.environ["CONTACTS_HASH_KEY"] = secrets.token_hex(16)
if not os.environ.get("CONTACTS_ENCRYPTION_KEY"):
    from cryptography.fernet import Fernet

    os.environ["CONTACTS_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

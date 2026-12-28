"""GitHub runner only: the test certificate, and the check's SQLite database copied into the runner's SQL Server.

Accounts (passwords made in the run, never written or printed): `loader` fills the database, `reader` may only read (the app
signs in with it), `writer` may also write (the app must refuse it)."""
from __future__ import annotations

import datetime as dt
import os
import secrets
import sqlite3
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

HOST = "127.0.0.1"
PORT = int(os.environ.get("CORECHECK_SQL_PORT") or 0)
CA = os.environ.get("CORECHECK_SQL_CA", "")
SCHEMA = os.environ.get("SQLSERVER_SCHEMA") or "dbo"  # the schema the tables are made in
READER, WRITER, LOADER = "autorag_ci_ro", "autorag_ci_rw", "autorag_ci_load"
PASSWORDS = {name: "Qq7-" + secrets.token_urlsafe(24) for name in (READER, WRITER, LOADER)}
TYPES_MADE: list[str] = []


def pki(folder: Path) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    import ipaddress

    folder.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)

    def name(text: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    def usage(ca: bool) -> x509.KeyUsage:
        return x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=not ca,
                             data_encipherment=False, key_agreement=False, key_cert_sign=ca, crl_sign=ca,
                             encipher_only=False, decipher_only=False)

    ca_key, key = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))

    def build(subject: str, public: Any, ca: bool) -> x509.CertificateBuilder:
        return (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name("autorag ci ca")).public_key(public)
                .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
                .not_valid_after(now + dt.timedelta(days=30))
                .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
                .add_extension(usage(ca), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False))

    ca_cert = build("autorag ci ca", ca_key.public_key(), True).sign(ca_key, hashes.SHA256())
    cert = (build("localhost", key.public_key(), False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                        x509.IPAddress(ipaddress.ip_address(HOST))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    password = secrets.token_urlsafe(24)
    # the encryption Windows' certificate import reads
    enc = (serialization.PrivateFormat.PKCS12.encryption_builder().kdf_rounds(50000)
           .key_cert_algorithm(pkcs12.PBES.PBESv1SHA1And3KeyTripleDESCBC).hmac_hash(hashes.SHA1())
           .build(password.encode()))
    (folder / "server.pfx").write_bytes(pkcs12.serialize_key_and_certificates(b"sql", key, cert, None, enc))
    (folder / "pfx.pass").write_text(password, encoding="ascii")
    (folder / "ca.pem").write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))


def _admin(batch: str, database: str = "master") -> None:
    """One batch by the runner's own Windows sign-in, through stdin (no password on a command line)."""
    done = subprocess.run(["sqlcmd", "-E", "-S", r".\SQLEXPRESS", "-b", "-d", database], input=batch + "\nGO\n",
                          text=True, capture_output=True, timeout=600)
    if done.returncode != 0:
        raise RuntimeError("sqlcmd failed: " + (done.stdout + done.stderr)[-600:].replace(batch, "[batch]"))


def connect(database: str) -> Any:
    import pytds

    return pytds.connect(server=HOST, port=PORT, database=database, user=LOADER, password=PASSWORDS[LOADER], autocommit=True)


def q(name: str) -> str:
    return "[" + name.replace("]", "]]") + "]"


def execute(database: str, statement: str) -> None:
    with connect(database) as conn, conn.cursor() as cur:
        cur.execute(statement)


def _kind(declared: str, values: list[Any], key: bool) -> tuple[str, Any]:
    """(SQL Server type, converter) of a SQLite column: the declared type, held only when every stored value fits it."""
    text = declared.upper()
    there = [v for v in values if v is not None]

    def all_fit(convert: Any) -> bool:
        try:
            for value in there:
                convert(value)
            return True
        except (ValueError, TypeError, ArithmeticError):
            return False

    def whole(value: Any) -> int:
        if isinstance(value, str) or int(value) != value:
            raise ValueError(value)
        return int(value)

    def moment(value: Any) -> dt.datetime:
        return dt.datetime.fromisoformat(str(value))

    def day(value: Any) -> dt.date:
        return dt.date.fromisoformat(str(value))

    def exact(value: Any) -> Decimal:
        number = Decimal(str(value))
        if number != number.quantize(Decimal("0.0001")):
            raise ValueError(value)
        return number

    if "BLOB" in text or "IMAGE" in text or any(isinstance(v, bytes) for v in there):
        import pytds  # typed as bytes, else the driver sends a picture as text

        return "varbinary(max)", lambda v: pytds.Binary(v if isinstance(v, bytes) else str(v).encode("utf-8"))
    if "DATE" in text:
        if all_fit(day):
            return "date", day
        if all_fit(moment):
            return "datetime2(3)", moment
    if ("INT" in text or "BOOL" in text) and all_fit(whole):
        return "int" if all(abs(int(v)) < 2 ** 31 for v in there) else "bigint", whole
    if ("NUMERIC" in text or "DECIMAL" in text or "MONEY" in text) and all_fit(exact):
        return "decimal(19,4)", exact
    if any(x in text for x in ("REAL", "FLOA", "DOUB", "NUMERIC", "DECIMAL", "MONEY")) and all_fit(float):
        return "float", float
    longest = max((len(str(v)) for v in there), default=0)
    size = "450" if key else "max" if longest > 4000 else str(min(4000, max(50, longest * 2)))
    return f"nvarchar({size})", str


def load(sqlite_path: Path, database: str) -> None:
    """A new server database holding the tables, keys and rows of the SQLite file, and the three accounts."""
    _admin(f"CREATE DATABASE {q(database)};")
    batch = []
    for login in (LOADER, READER, WRITER):
        batch.append(f"IF SUSER_ID('{login}') IS NULL CREATE LOGIN {login} WITH PASSWORD='{PASSWORDS[login]}', CHECK_POLICY=OFF;"
                     f" ELSE ALTER LOGIN {login} WITH PASSWORD='{PASSWORDS[login]}';")
    _admin("\n".join(batch))
    roles = {LOADER: ("db_owner",), READER: ("db_datareader",), WRITER: ("db_datareader", "db_datawriter")}
    _admin("\n".join([f"CREATE USER {u} FOR LOGIN {u};" for u in roles]
                     + [f"ALTER ROLE {role} ADD MEMBER {u};" for u, given in roles.items() for role in given]), database)
    if SCHEMA != "dbo":  # statements without a schema, run by the loader, reach the same tables
        _admin(f"CREATE SCHEMA {q(SCHEMA)};", database)
        _admin(f"ALTER USER {LOADER} WITH DEFAULT_SCHEMA = {q(SCHEMA)};", database)
    source = sqlite3.connect(sqlite_path)
    source.text_factory = lambda raw: raw.decode("utf-8", "replace")
    tables = [r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    links: list[tuple[str, str]] = []
    with connect(database) as conn, conn.cursor() as cur:
        for table in tables:
            info = source.execute(f'PRAGMA table_info("{table}")').fetchall()
            foreign = source.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()
            keys = [c[1] for c in sorted(info, key=lambda c: c[5]) if c[5]]
            linked = {f[3] for f in foreign}
            rows = source.execute(f'SELECT * FROM "{table}"').fetchall()
            made, converters, marks = [], [], []
            for index, column in enumerate(info):
                _cid, name, declared, notnull, _default, pk = column
                kind, convert = _kind(declared or "", [r[index] for r in rows], bool(pk) or name in linked)
                converters.append(convert)
                marks.append("CONVERT(varbinary(max), %s)" if kind == "varbinary(max)" else "%s")  # an empty one too
                TYPES_MADE.append(f"{table}.{name}: {declared} -> {kind}")
                made.append(f"{q(name)} {kind}{' NOT NULL' if pk or notnull else ' NULL'}")
            if keys:
                made.append("PRIMARY KEY ({})".format(", ".join(q(k) for k in keys)))
            cur.execute(f"CREATE TABLE {q(SCHEMA)}.{q(table)} ({', '.join(made)})")
            if rows:
                put = f"INSERT INTO {q(SCHEMA)}.{q(table)} VALUES ({', '.join(marks)})"
                values = [tuple(None if v is None else c(v) for c, v in zip(converters, r)) for r in rows]
                conn.autocommit = False
                cur.executemany(put, values)
                conn.commit()
                conn.autocommit = True
            for number in sorted({f[0] for f in foreign}):
                parts = sorted((f for f in foreign if f[0] == number), key=lambda f: f[1])
                target = parts[0][2]
                there = [f[4] for f in parts]
                if None in there:
                    there = [c[1] for c in sorted(source.execute(f'PRAGMA table_info("{target}")').fetchall(), key=lambda c: c[5])
                             if c[5]]
                links.append((table, "ALTER TABLE {0}.{{}} WITH NOCHECK ADD FOREIGN KEY ({{}}) REFERENCES {0}.{{}} ({{}})".format(q(SCHEMA)).format(
                    q(table), ", ".join(q(f[3]) for f in parts), q(target), ", ".join(q(c) for c in there))))
        for table, statement in links:
            try:
                cur.execute(statement)
            except Exception as exc:  # noqa: BLE001 - said: the server then knows one link less than the file
                print(f"LINK NOT MADE on {table}: {type(exc).__name__}: {str(exc)[:200]}", flush=True)
    source.close()


if __name__ == "__main__":
    if sys.argv[1] == "pki":
        pki(Path(sys.argv[2]))

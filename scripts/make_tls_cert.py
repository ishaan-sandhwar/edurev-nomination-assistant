"""A TLS certificate for serving the portal over https on this machine's network.

Over plain http, anyone on the same wifi can read every access code typed into the
sign-in box and every session token after it - one ARP-spoofing tool is enough -
and can rewrite the pages on their way to the browser. https closes that. On a
laptop with no domain name, the certificate has to be one this machine makes.

    python scripts/make_tls_cert.py                 # localhost + this machine's addresses
    python scripts/make_tls_cert.py --host 192.168.1.20 --host edurev.local

Writes ``outputs/secrets/tls/cert.pem`` and ``key.pem`` (gitignored with the rest
of ``outputs/``) and prints the certificate's SHA-256 fingerprint.

**A self-made certificate warns in every browser, and that warning is the whole
point of checking the fingerprint.** Someone intercepting the connection can offer
a self-made certificate too, and it warns just the same. Before accepting the
warning on a phone, open the certificate details and compare the SHA-256
fingerprint with the one printed here. They match, or you are not talking to this
laptop. Installing ``cert.pem`` as trusted on the devices that will use the portal
removes the warning, and with it the chance to click through the wrong one.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import ipaddress
import socket
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TLS_DIR = PROJECT_ROOT / "outputs" / "secrets" / "tls"
VALID_DAYS = 397  # the longest lifetime current browsers accept for a server certificate


def local_addresses() -> list[str]:
    """This machine's IPv4 addresses on its networks, loopback first."""
    found = {"127.0.0.1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    # The address a phone on the same wifi would use: the one the default route leaves from.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            found.add(probe.getsockname()[0])
    except OSError:
        pass
    return sorted(found, key=lambda item: (item != "127.0.0.1", item))


def build(hosts: list[str]) -> tuple[bytes, bytes, str]:
    """A self-signed certificate for ``hosts``: PEM certificate, PEM key, fingerprint."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    names: list[x509.GeneralName] = []
    for host in hosts:
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            names.append(x509.DNSName(host))

    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "EDU Revolution portal")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=VALID_DAYS))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    fingerprint = certificate.fingerprint(hashes.SHA256()).hex(":").upper()
    return (
        certificate.public_bytes(serialization.Encoding.PEM),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
        fingerprint,
    )


def main(argv: list[str] | None = None) -> int:
    """Write the certificate and key, and print what to check."""
    parser = argparse.ArgumentParser(description="Make a TLS certificate for this machine.")
    parser.add_argument("--host", action="append", default=[], help="an extra name or address")
    parser.add_argument("--out", default=str(TLS_DIR), help="where to write cert.pem and key.pem")
    args = parser.parse_args(argv)

    hosts = ["localhost", *local_addresses(), *args.host]
    hosts = list(dict.fromkeys(hosts))
    certificate, key, fingerprint = build(hosts)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "cert.pem").write_bytes(certificate)
    key_path = out / "key.pem"
    key_path.write_bytes(key)
    # Owner-only where the platform honours it; Windows keeps the folder's permissions.
    with contextlib.suppress(OSError):
        key_path.chmod(0o600)

    print(f"Certificate for: {', '.join(hosts)}")
    print(f"Written to:      {out}")
    print(f"SHA-256:         {fingerprint}")
    print("\nCompare that fingerprint on each device before accepting the browser's warning.")
    print("Serve with:      python scripts/serve.py --tls")
    return 0


if __name__ == "__main__":
    sys.exit(main())

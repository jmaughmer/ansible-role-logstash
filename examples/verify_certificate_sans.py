#!/usr/bin/env python3
"""Statically verify required DNS and IP SANs in an X.509 certificate.

This performs no network connection and does not create or modify certificates.
It uses openssl's read-only subjectAltName extension output.
"""
import argparse
import re
import subprocess
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("certificate", help="PEM certificate to inspect")
    parser.add_argument("--dns", action="append", default=[], help="required DNS SAN (repeatable)")
    parser.add_argument("--ip", action="append", default=[], help="required IP SAN (repeatable)")
    args = parser.parse_args()

    result = subprocess.run(
        ["openssl", "x509", "-in", args.certificate, "-noout", "-ext", "subjectAltName"],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        print(result.stderr.strip() or "openssl could not read the certificate", file=sys.stderr)
        return 2

    text = result.stdout
    dns = set(re.findall(r"DNS:([^,\s]+)", text))
    ips = set(re.findall(r"IP Address:([^,\s]+)", text))
    missing = [f"DNS:{name}" for name in args.dns if name not in dns]
    missing += [f"IP Address:{address}" for address in args.ip if address not in ips]
    if missing:
        print("Missing required SANs: " + ", ".join(missing), file=sys.stderr)
        return 1

    print("Required SANs are present: " + ", ".join(args.dns + args.ip))
    return 0


if __name__ == "__main__":
    sys.exit(main())

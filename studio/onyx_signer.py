"""Submit report commitments with the operator's dedicated Onyx keybase."""

import errno
import fcntl
import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from time import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from . import chain

logger = logging.getLogger(__name__)


class SignerError(RuntimeError):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


TOKEN_PATTERN = r"[0-9a-f]{64}"
DIGEST_PATTERN = r"[0-9a-f]{64}"
SIGNER_PATH = "/realmproof/register"
MAX_PUBLIC_VALUES_BYTES = 8192


def registration_args(digest, summary):
    if not isinstance(digest, str) or not re.fullmatch(DIGEST_PATTERN, digest):
        raise SignerError("Invalid evidence digest.", 400)
    _, report_registry = chain.evidence_registry()
    if not report_registry and summary is None:
        return "RegisterEvidence", ["-args", digest]
    if (
        not report_registry or not isinstance(summary, dict)
        or set(summary) != {"source", "verdict", "matched", "total", "values"}
        or not isinstance(summary["source"], str)
        or not re.fullmatch(DIGEST_PATTERN, summary["source"])
        or summary["verdict"] not in ("passed", "failed", "inconclusive")
        or type(summary["matched"]) is not int or type(summary["total"]) is not int
        or not 0 <= summary["matched"] <= summary["total"] <= 100000
        or summary["verdict"] != (
            "inconclusive" if not summary["total"] else
            "passed" if summary["matched"] == summary["total"] else "failed"
        )
    ):
        raise SignerError("Invalid evidence summary for the configured registry.", 400)
    details = summary["values"]
    if not isinstance(details, str) or not details or "\x00" in details:
        raise SignerError("The report has invalid result values.", 400)
    if len(details.encode("utf-8")) > MAX_PUBLIC_VALUES_BYTES:
        raise SignerError("The report exceeds the on-chain limit. Download the complete JSON instead.", 413)
    values = (digest, summary["source"], summary["verdict"], str(summary["matched"]), str(summary["total"]), details)
    return "RegisterDetailedReport", [argument for value in values for argument in ("-args", value)]


def register(digest, summary=None):
    registration_args(digest, summary)
    token = os.environ.get("REALMPROOF_ONYX_SIGNER_TOKEN")
    if token is None:
        return register_local(digest, summary) if summary is not None else register_local(digest)
    if not re.fullmatch(TOKEN_PATTERN, token) or not os.environ.get("REALMPROOF_ONYX_RPC_RELAY", "").strip():
        raise SignerError("The private Onyx signer is not configured correctly.")
    payload = {"digest": digest}
    if summary is not None:
        payload["summary"] = summary
    request = Request(
        chain.rpc_endpoint("testnet") + SIGNER_PATH,
        data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    try:
        with build_opener(chain.NoRedirect(), ProxyHandler({})).open(request, timeout=30) as response:
            payload = json.loads(response.read(2049))
            if not isinstance(payload, dict) or type(payload.get("registered")) is not bool:
                raise ValueError
            if (response.status, payload["registered"]) not in {(200, True), (202, False)}:
                raise ValueError
            return payload["registered"]
    except HTTPError as exc:
        if exc.code == 429:
            raise SignerError("The private Onyx signer is busy. Try again shortly.", 429) from exc
        if exc.code in (401, 403):
            raise SignerError("The private Onyx signer rejected authentication.") from exc
        raise SignerError("The private Onyx signer could not register the evidence.") from exc
    except TimeoutError:
        return False  # The host may have submitted before the timeout.
    except (URLError, OSError, ValueError) as exc:
        raise SignerError("The private Onyx signer is unavailable.") from exc


def register_local(digest, summary=None):
    function, args = registration_args(digest, summary)
    realm, _ = chain.evidence_registry()
    home = os.environ.get("REALMPROOF_ONYX_KEY_HOME")
    key = os.environ.get("REALMPROOF_ONYX_KEY_NAME")
    password_file = os.environ.get("REALMPROOF_ONYX_PASSWORD_FILE")
    binary = shutil.which("gnokey")
    if not all((home, key, password_file, binary)) or key.startswith("-"):
        raise SignerError("Server registration is not configured. Ask the RealmProof operator to configure the Onyx testnet signer.")
    try:
        with Path(password_file).open("rb") as secret:
            password = secret.read(4097).rstrip(b"\r\n")
        if not password or len(password) > 4096 or b"\n" in password or b"\r" in password:
            raise SignerError("The server signer password file is invalid.")

        # Every worker using this keybase shares a lock and cooldown.
        with (Path(home) / ".realmproof-onyx.lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if chain.evidence_registered(digest):
                return True
            lock.seek(0)
            last = float(lock.read() or 0)
            now = time()
            if now - last < 15:
                raise SignerError("The Onyx signer is cooling down. Try again in a few seconds.", 429)
            lock.seek(0)
            lock.truncate()
            lock.write(str(now))
            lock.flush()

            chain_id = chain.NETWORKS["testnet"][0]
            rpc_url = chain.rpc_endpoint("testnet")
            # Detailed reports write up to 8 KiB into realm storage.
            gas_wanted, gas_fee = ("50000000", "50000ugnot") if summary is not None else ("3000000", "3000ugnot")
            result = subprocess.run(
                [binary, "maketx", "call", "-home", home, "-insecure-password-stdin",
                 "-pkgpath", realm, "-func", function,
                 *args, "-chainid", chain_id, "-remote", rpc_url,
                 "-gas-fee", gas_fee, "-gas-wanted", gas_wanted,
                 "-simulate", "test", "-broadcast=true", key],
                input=password + b"\n", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=15, check=False,
            )
            if result.returncode != 0:
                logger.warning("Onyx signer exited with status %s", result.returncode)
                raise SignerError("The Onyx signer could not submit the transaction. Ask the operator to check the testnet key, balance and RPC access.", 502)
    except subprocess.TimeoutExpired:
        # A broadcast may have reached the node after the connection timed out.
        return False
    except OSError as exc:
        if exc.errno in {errno.EAGAIN, errno.EWOULDBLOCK}:
            raise SignerError("The Onyx signer is processing another request. Try again shortly.", 429) from exc
        raise SignerError("The server could not access its Onyx signer.") from exc
    except ValueError as exc:
        raise SignerError("The server Onyx signer state is invalid.") from exc
    return False

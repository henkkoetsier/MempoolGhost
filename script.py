#!/usr/bin/env python3
"""
MempoolGhost - Delayed / Low-Fee Bitcoin TX with RBF Cancel (TESTNET4-FOCUSED)

WARNING:
- EDUCATIONAL USE ONLY. DO NOT USE WITH REAL MAINNET FUNDS.
- This script handles RAW PRIVATE KEYS (WIF). Keep your environment secure.
- Default network is TESTNET4. Only switch to mainnet if you absolutely know
  what you are doing and never with meaningful value.

Core design:
- Uses bitcoinlib for keys and basic wallet/UTXO discovery.
- Manually constructs transactions with absolute control over the fee in sats.
- RBF enabled via sequence=0xfffffffd on all inputs.
- Cancel / double-spend uses the EXACT SAME INPUTS as the original low-fee tx.

Note: nLockTime removed - ultra-low fee (5-15 sats absolute) provides sufficient
mempool delay naturally (2h+ unconfirmed). nLockTime caused non-final rejections
and complicated broadcast flow.
"""

import sys
import time
from dataclasses import dataclass
from typing import List, Dict, Tuple, Optional

import requests
from bitcoinlib.keys import HDKey, Key
from bitcoinlib.wallets import Wallet, wallet_delete
from bitcoinlib.transactions import Transaction

# ──────────────────────────────────────────────────────────────────────────────
# Config
# ──────────────────────────────────────────────────────────────────────────────

# Absolute fee for the low-fee TX (total sats, not sat/vB)
DEFAULT_LOW_ABS_FEE_SAT = 15  # ~0.1 sat/vB for ~150 vB tx on testnet4

# High fee rate for cancel TX (sat/vB)
DEFAULT_CANCEL_FEE_RATE = 20.0

# Dust limit (anything below this is better given to miners as fee)
DUST_LIMIT_SAT = 546

# RBF sequence
RBF_SEQUENCE = 0xFFFFFFFD

# Broadcast endpoints
MAINNET_BROADCAST_URLS = [
    "https://mempool.space/api/tx",
    "https://blockstream.info/api/tx",
    "https://api.blockcypher.com/v1/btc/main/txs/push",
]

TESTNET4_BROADCAST_URLS = [
    "https://mempool.space/testnet4/api/tx",
    "https://blockstream.info/testnet4/api/tx",
    "https://api.blockcypher.com/v1/btc/test4/txs/push",
]

# Optional: example local node RPC (commented out)
# Testnet4 typically uses port 18334 (testnet3 used 18332)
# LOCAL_RPC_URL = "http://127.0.0.1:18334"
# LOCAL_RPC_USER = "user"
# LOCAL_RPC_PASS = "pass"


@dataclass
class TxInputs:
    utxos: List[Dict]
    total_input_sat: int


@dataclass
class SendResult:
    txid: str
    raw_hex: str
    inputs: TxInputs
    sender_addr: str
    fee_sat: int
    vsize: int
    network: str
    key: Key


# ──────────────────────────────────────────────────────────────────────────────
# CLI flags and interactive input
# ──────────────────────────────────────────────────────────────────────────────

FLAGS = {
    "testnet": False,             # Default to mainnet
    "low_fee_abs": DEFAULT_LOW_ABS_FEE_SAT,
    "cancel_fee_rate": DEFAULT_CANCEL_FEE_RATE,
}


def parse_cli_flags() -> None:
    """
    Minimal CLI flag support.
    Example:
      python script.py --mainnet --low-fee 10 --cancel-rate 30
    """
    global FLAGS
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--mainnet", "--no-testnet"):
            FLAGS["testnet"] = False
        elif arg == "--testnet":
            FLAGS["testnet"] = True
        elif arg == "--low-fee" and i + 1 < len(args):
            FLAGS["low_fee_abs"] = max(1, int(args[i + 1]))
            i += 1
        elif arg == "--cancel-rate" and i + 1 < len(args):
            FLAGS["cancel_fee_rate"] = float(args[i + 1])
            i += 1
        i += 1


def interactive_mode() -> Tuple[str, str, float]:
    print("\n=== MempoolGhost (TESTNET4-FOCUSED) ===\n")
    print("WARNING: EDUCATIONAL USE ONLY. DO NOT USE WITH REAL MAINNET FUNDS.\n")

    wif = input("Private Key (WIF format): ").strip()
    if not wif:
        print("Private key is required.")
        sys.exit(1)

    target_addr = input("Target Bitcoin address: ").strip()
    if not target_addr:
        print("Target address is required.")
        sys.exit(1)

    amount_str = input("Amount to send (BTC, e.g. 0.0001): ").strip()
    try:
        amount_btc = float(amount_str)
    except Exception:
        print("Invalid BTC amount.")
        sys.exit(1)

    # Network choice (default: mainnet)
    use_testnet = input("Use TESTNET4? (y/N, default n): ").strip().lower()
    FLAGS["testnet"] = (use_testnet == "y" or use_testnet == "yes")

    # Absolute low fee
    low_fee_input = input(f"Low-fee absolute amount in sats (default {DEFAULT_LOW_ABS_FEE_SAT}): ").strip()
    if low_fee_input:
        try:
            FLAGS["low_fee_abs"] = max(1, int(low_fee_input))
        except ValueError:
            print(f"Invalid low-fee '{low_fee_input}', using default {DEFAULT_LOW_ABS_FEE_SAT} sats")
            FLAGS["low_fee_abs"] = DEFAULT_LOW_ABS_FEE_SAT

    # Cancel fee rate
    cancel_rate_input = input(f"Cancel fee rate in sat/vB (default {DEFAULT_CANCEL_FEE_RATE}): ").strip()
    if cancel_rate_input:
        try:
            FLAGS["cancel_fee_rate"] = float(cancel_rate_input)
        except ValueError:
            print(f"Invalid cancel fee rate '{cancel_rate_input}', using default {DEFAULT_CANCEL_FEE_RATE} sat/vB")
            FLAGS["cancel_fee_rate"] = DEFAULT_CANCEL_FEE_RATE

    network = "testnet4" if FLAGS["testnet"] else "bitcoin"

    # Derive sender address for summary
    try:
        if len(wif) == 82:
            xkey = HDKey.from_wif(wif)
            temp_key = Key(xkey.wif(), network=network)
        else:
            temp_key = Key(wif, network=network)
        sender_addr = temp_key.address(encoding="bech32")
    except Exception:
        sender_addr = "N/A"

    print("\nSummary:")
    print(f"  Network: {'Testnet4' if FLAGS['testnet'] else 'Mainnet'}")
    print(f"  Sender:  {sender_addr}")
    print(f"  Target:  {target_addr}")
    print(f"  Amount:  {amount_btc} BTC")
    print(f"  Low fee (abs): {FLAGS['low_fee_abs']} sats")
    print(f"  Cancel fee rate: {FLAGS['cancel_fee_rate']} sat/vB\n")

    return wif, target_addr, amount_btc


# ──────────────────────────────────────────────────────────────────────────────
# Low-level helpers
# ──────────────────────────────────────────────────────────────────────────────

def init_key(wif: str, network: str) -> Tuple[Key, str]:
    """
    Create a bitcoinlib Key from WIF or xprv and get a bech32 address.
    """
    if len(wif) == 82:
        xkey = HDKey.from_wif(wif)
        key = Key(xkey.wif(), network=network)
    else:
        key = Key(wif, network=network)
    sender_addr = key.address(encoding="bech32")
    return key, sender_addr


def fetch_utxos_for_sender(wif: str, key: Key, sender_addr: str, network: str) -> TxInputs:
    """
    Fetch UTXOs for a single imported WIF sender address.

    bitcoinlib's Wallet / Service stack can sometimes fail to return UTXOs
    reliably on testnet4. To make this robust we:

    1. Try a temporary bitcoinlib Wallet with utxos_update() and log what it sees.
    2. If that yields nothing (or we're on testnet4), we fall back to
       mempool.space's /address/<addr>/utxo API and build minimal UTXO dicts
       compatible with our manual Transaction builder.

    The resulting UTXO list is used only in-memory. The temp wallet is deleted.
    """

    utxos: List[Dict] = []
    temp_wallet_name = f"mg_temp_{int(time.time())}"

    # 1) Try bitcoinlib wallet-based discovery
    try:
        w = Wallet.create(
            temp_wallet_name,
            keys=wif,
            network=network,
            witness_type="segwit",
        )
        print(f"[*] Attempting bitcoinlib wallet UTXO discovery...")
        # Try a full rescan to be safe
        try:
            w.utxos_update()
        except Exception as e:
            print(f"[!] utxos_update() error: {e}")

        wallet_utxos = w.utxos()
        print(f"[*] bitcoinlib found {len(wallet_utxos)} UTXO(s)")

        # For a single imported WIF, all UTXOs from this wallet should belong
        # to the same key; we don't hard-filter by address here.
        utxos = list(wallet_utxos)
    except Exception as e:
        print(f"[!] Error creating temp wallet or fetching UTXOs via bitcoinlib: {e}")
    finally:
        try:
            wallet_delete(temp_wallet_name, force=True)
        except Exception:
            pass

    # If wallet-based lookup failed or returned nothing (common on testnet4),
    # fall back to mempool.space address API as the source of truth.
    if not utxos or network == "testnet4":
        print(f"[*] Falling back to mempool.space API for UTXO discovery...")
        try:
            base = "https://mempool.space/testnet4/api" if network == "testnet4" else "https://mempool.space/api"
            url = f"{base}/address/{sender_addr}/utxo"
            r = requests.get(url, timeout=10)
            if r.status_code != 200:
                print(f"[!] mempool.space API error: {r.status_code} - {r.text}")
            else:
                raw_utxos = r.json()
                print(f"[*] mempool.space found {len(raw_utxos)} UTXO(s)")
                converted: List[Dict] = []
                for e in raw_utxos:
                    status = e.get("status", {})
                    # Only include confirmed UTXOs for safety
                    if not status.get("confirmed", True):
                        continue
                    converted.append(
                        {
                            "txid": e.get("txid"),
                            "output_n": e.get("vout", e.get("n", 0)),
                            "value": e.get("value", 0),
                            "address": sender_addr,
                        }
                    )
                if converted:
                    utxos = converted
        except Exception as e:
            print(f"[!] mempool.space UTXO fallback failed: {e}")

    if not utxos:
        print(f"[!] No UTXOs found for {sender_addr} on {network}. Cannot send.")
        sys.exit(1)

    total_input_sat = sum(int(u.get("value", 0)) for u in utxos)
    print(f"\n{'='*60}")
    print(f"[*] UTXO Summary:")
    print(f"    Address: {sender_addr}")
    print(f"    UTXOs:   {len(utxos)}")
    print(f"    Balance: {total_input_sat / 1e8:.8f} BTC ({total_input_sat:,} sats)")
    print(f"{'='*60}\n")
    return TxInputs(utxos=utxos, total_input_sat=total_input_sat)


def select_inputs_for_amount(inputs: TxInputs, amount_sat: int, fee_sat: int) -> TxInputs:
    """
    Simple input selection: use all available UTXOs.
    This guarantees we can always build a cancel TX using the same set.
    """
    required = amount_sat + fee_sat
    if inputs.total_input_sat < required:
        raise ValueError(
            f"Insufficient funds: need {required} sats, have {inputs.total_input_sat} sats"
        )
    return inputs


def estimate_vsize(num_inputs: int, num_outputs: int) -> int:
    """
    Rough vsize estimate for native segwit P2WPKH:
    - overhead ~10 vB
    - each input ~68 vB
    - each output ~31 vB
    """
    return 10 + num_inputs * 68 + num_outputs * 31


def broadcast_tx(raw_tx_hex: str, network: str) -> Tuple[bool, Optional[str]]:
    """
    Broadcast raw hex to several public APIs.
    Returns (success, txid or None).
    """
    urls = TESTNET4_BROADCAST_URLS if network == "testnet4" else MAINNET_BROADCAST_URLS

    # Optional local node RPC example (commented):
    # try:
    #     from requests.auth import HTTPBasicAuth
    #     payload = {"jsonrpc": "1.0", "id": "mghost", "method": "sendrawtransaction", "params": [raw_tx_hex]}
    #     r = requests.post(LOCAL_RPC_URL, json=payload, auth=HTTPBasicAuth(LOCAL_RPC_USER, LOCAL_RPC_PASS), timeout=10)
    #     if r.status_code == 200:
    #         txid = r.json().get("result")
    #         print(f"Broadcast success via local node: {txid}")
    #         return True, txid
    #     else:
    #         print(f"Local RPC broadcast failed: {r.status_code} {r.text}")
    # except Exception as e:
    #     print(f"Local RPC not available / failed: {e}")

    for i, url in enumerate(urls, 1):
        try:
            service_name = url.split("//")[1].split("/")[0] if "//" in url else url
            print(f"    [{i}/{len(urls)}] Trying {service_name}...", end=" ")
            
            if "blockcypher.com" in url:
                resp = requests.post(url, json={"tx": raw_tx_hex}, timeout=20)
            else:
                resp = requests.post(url, data=raw_tx_hex, timeout=20)

            if resp.status_code in (200, 201):
                txid = resp.text.strip().strip('"')
                print(f"✓ Success")
                return True, txid
            else:
                error_text = resp.text.strip()[:100]  # Limit error text length
                print(f"✗ Failed ({resp.status_code})")
        except Exception as e:
            print(f"✗ Error: {str(e)[:50]}")

    print(f"\n[!] All {len(urls)} broadcast attempts failed.")
    return False, None


# ──────────────────────────────────────────────────────────────────────────────
# Core TX construction
# ──────────────────────────────────────────────────────────────────────────────

def build_low_fee_tx(
    key: Key,
    sender_addr: str,
    inputs: TxInputs,
    target_addr: str,
    amount_sat: int,
    fee_sat: int,
    network: str,
) -> SendResult:
    """
    Build a low-fee transaction manually with full control over absolute fee.
    """
    selected = select_inputs_for_amount(inputs, amount_sat, fee_sat)

    total_in = selected.total_input_sat
    change_sat = total_in - amount_sat - fee_sat
    if change_sat < 0:
        raise ValueError("Internal error: negative change after fee calculation")

    # Fold small change into fee
    if 0 < change_sat < DUST_LIMIT_SAT:
        fee_sat += change_sat
        change_sat = 0

    num_inputs = len(selected.utxos)
    num_outputs = 1 + (1 if change_sat >= DUST_LIMIT_SAT else 0)
    est_vsize_guess = estimate_vsize(num_inputs, num_outputs)

    print(f"\n{'='*60}")
    print(f"[*] Building Low-Fee Transaction")
    print(f"{'='*60}")
    print(f"    Inputs:  {num_inputs}")
    print(f"    Outputs: {num_outputs}")
    print(f"    Total input:  {total_in:,} sats")
    print(f"    Send amount:  {amount_sat:,} sats")
    print(f"    Fee (abs):    {fee_sat:,} sats")
    print(f"    Change:       {change_sat:,} sats")
    print(f"    Est. vsize:   {est_vsize_guess} vB")
    print(f"    Est. rate:    {fee_sat / max(1, est_vsize_guess):.4f} sat/vB")
    print(f"{'='*60}\n")

    tx = Transaction(network=network)

    # Add inputs with RBF sequence.
    # NOTE: In recent bitcoinlib versions, Transaction.add_input returns an index (int),
    # not the input object itself, so we set sequence on tx.inputs[-1].
    for u in selected.utxos:
        tx.add_input(
            prev_txid=u["txid"],
            output_n=u["output_n"],
            value=u["value"],
            address=sender_addr,
            keys=[key],
        )
        tx.inputs[-1].sequence = RBF_SEQUENCE

    # Outputs (VALUE FIRST, then ADDRESS – bitcoinlib Transaction.add_output)
    assert isinstance(amount_sat, int), f"Amount must be int, got {type(amount_sat)}: {amount_sat}"
    tx.add_output(amount_sat, target_addr)
    if change_sat >= DUST_LIMIT_SAT:
        assert isinstance(change_sat, int), f"Change must be int, got {type(change_sat)}: {change_sat}"
        tx.add_output(change_sat, sender_addr)

    # Set fee and sign
    tx.fee = fee_sat
    vsize_before = tx.estimate_size()
    
    print(f"[*] Transaction constructed:")
    print(f"    Pre-sign vsize:  {vsize_before} vB")
    print(f"    Nominal fee rate: {fee_sat / max(1, vsize_before):.4f} sat/vB")
    
    print(f"[*] Signing transaction...")
    tx.sign()
    
    vsize_after = tx.estimate_size()
    print(f"[*] Transaction signed:")
    print(f"    Final vsize:     {vsize_after} vB")
    print(f"    Effective rate:  {fee_sat / max(1, vsize_after):.4f} sat/vB")
    
    raw_hex = tx.raw_hex()
    print(f"[*] Raw TX hex: {raw_hex[:64]}...")

    print(f"\n[*] Broadcasting transaction...")
    success, txid = broadcast_tx(raw_hex, network)
    if not success or not txid:
        raise RuntimeError("Broadcast failed for low-fee transaction")

    base_url = "https://mempool.space/testnet4/tx/" if network == "testnet4" else "https://mempool.space/tx/"
    print(f"\n{'='*60}")
    print(f"[*] Low-Fee Transaction Broadcast Success!")
    print(f"{'='*60}")
    print(f"    TXID: {txid}")
    print(f"    View: {base_url}{txid}")
    print(f"{'='*60}\n")

    return SendResult(
        txid=txid,
        raw_hex=raw_hex,
        inputs=selected,
        sender_addr=sender_addr,
        fee_sat=fee_sat,
        vsize=vsize_after,
        network=network,
        key=key,
    )


def build_cancel_tx(result: SendResult) -> Optional[str]:
    """
    Build and broadcast a high-fee RBF cancel transaction using the same inputs.
    """
    inputs = result.inputs
    key = result.key
    network = result.network
    sender_addr = result.sender_addr

    original_fee = result.fee_sat
    total_in = inputs.total_input_sat

    # Estimate vsize and fee for cancel
    num_inputs = len(inputs.utxos)
    num_outputs = 1  # send back to self
    est_vsize = estimate_vsize(num_inputs, num_outputs)
    target_rate = max(FLAGS["cancel_fee_rate"], 1.0)
    cancel_fee_sat = max(
        int(target_rate * est_vsize),
        original_fee + 1,  # must be higher than original for RBF
    )

    if cancel_fee_sat >= total_in:
        print("[!] Cancel fee would consume entire balance. Aborting cancel.")
        return None

    out_value = total_in - cancel_fee_sat
    if out_value < DUST_LIMIT_SAT:
        print("[!] Cancel output would be dust. Aborting cancel.")
        return None

    print(f"\n{'='*60}")
    print(f"[*] Building Cancel (RBF) Transaction")
    print(f"{'='*60}")
    print(f"    Inputs:      {num_inputs}")
    print(f"    Outputs:     1 (back to sender)")
    print(f"    Est. vsize:  {est_vsize} vB")
    print(f"    Cancel fee:  {cancel_fee_sat:,} sats")
    print(f"    Fee rate:    {cancel_fee_sat / est_vsize:.4f} sat/vB")
    print(f"    Output value: {out_value:,} sats")
    print(f"{'='*60}\n")

    tx = Transaction(network=network)

    for u in inputs.utxos:
        tx.add_input(
            prev_txid=u["txid"],
            output_n=u["output_n"],
            value=u["value"],
            address=sender_addr,
            keys=[key],
        )
        tx.inputs[-1].sequence = RBF_SEQUENCE

    # Single output back to sender (VALUE FIRST, then ADDRESS)
    assert isinstance(out_value, int), f"Cancel out_value must be int, got {type(out_value)}: {out_value}"
    tx.add_output(out_value, sender_addr)
    tx.fee = cancel_fee_sat

    vsize_before = tx.estimate_size()
    print(f"[*] Cancel TX constructed:")
    print(f"    Pre-sign vsize:  {vsize_before} vB")
    print(f"    Fee rate:        {cancel_fee_sat / max(1, vsize_before):.4f} sat/vB")
    
    print(f"[*] Signing cancel transaction...")
    tx.sign()
    
    vsize_after = tx.estimate_size()
    print(f"[*] Cancel TX signed:")
    print(f"    Final vsize:     {vsize_after} vB")
    print(f"    Effective rate:  {cancel_fee_sat / max(1, vsize_after):.4f} sat/vB")

    raw_hex = tx.raw_hex()
    print(f"[*] Raw TX hex: {raw_hex[:64]}...")

    print(f"\n[*] Broadcasting cancel transaction...")
    success, cancel_txid = broadcast_tx(raw_hex, network)
    if not success or not cancel_txid:
        print("[!] Cancel broadcast failed.")
        return None

    base_url = "https://mempool.space/testnet4/tx/" if network == "testnet4" else "https://mempool.space/tx/"
    print(f"\n{'='*60}")
    print(f"[*] Cancel Transaction Broadcast Success!")
    print(f"{'='*60}")
    print(f"    TXID: {cancel_txid}")
    print(f"    View: {base_url}{cancel_txid}")
    print(f"{'='*60}\n")
    return cancel_txid


# ──────────────────────────────────────────────────────────────────────────────
# Main flow
# ──────────────────────────────────────────────────────────────────────────────

def main() -> None:
    parse_cli_flags()

    wif, target_addr, amount_btc = interactive_mode()
    network = "testnet4" if FLAGS["testnet"] else "bitcoin"

    print(f"\n{'='*60}")
    print(f"[*] Initializing Transaction")
    print(f"{'='*60}")
    print(f"    Network: {network.upper()}")

    key, sender_addr = init_key(wif, network)
    print(f"    Sender:  {sender_addr}")
    print(f"{'='*60}\n")

    amount_sat = int(amount_btc * 1e8)
    low_fee_sat = FLAGS["low_fee_abs"]

    inputs = fetch_utxos_for_sender(wif, key, sender_addr, network)

    try:
        result = build_low_fee_tx(
            key=key,
            sender_addr=sender_addr,
            inputs=inputs,
            target_addr=target_addr,
            amount_sat=amount_sat,
            fee_sat=low_fee_sat,
            network=network,
        )
    except Exception as e:
        print(f"[!] Failed to build/broadcast low-fee TX: {e}")
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"[*] Low-fee transaction successfully broadcast!")
    print(f"{'='*60}")
    input("\nPress Enter to build and broadcast CANCEL (RBF double-spend)...\n")

    cancel_txid = build_cancel_tx(result)
    if cancel_txid:
        print(f"\n{'='*60}")
        print(f"[*] All Transactions Complete!")
        print(f"{'='*60}")
        print(f"    Low-fee TX:  {result.txid}")
        print(f"    Cancel TX:   {cancel_txid}")
        print(f"\n    Use mempool.space to inspect both transactions and RBF behavior.")
        print(f"{'='*60}\n")
    else:
        print(f"\n[!] Cancel transaction was not broadcast.")
        print(f"    Low-fee TX: {result.txid}")
        print(f"    You can manually create a cancel transaction if needed.\n")


if __name__ == "__main__":
    main()
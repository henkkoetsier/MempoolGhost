## MempoolGhost `script.py`

This repository contains a Python tool (`script.py`) that lets you:

- **Send a low-fee Bitcoin transaction** with RBF (Replace-By-Fee) enabled
- **Cancel the transaction** by broadcasting a high-fee RBF double-spend that uses the same inputs

The script supports **mainnet** and **testnet4** networks. **Default network is mainnet** (press Enter or type 'n' to use mainnet, or type 'y' to use testnet4).

### Features

- **Low-fee transactions**: Send transactions with absolute fee control (default: 15 sats total)
- **RBF-enabled**: All transactions use RBF sequence numbers, allowing replacement
- **Cancel capability**: Build and broadcast a high-fee cancel transaction that double-spends the original
- **Network support**: Works with Bitcoin mainnet and testnet4
- **UTXO discovery**: Automatically fetches UTXOs via bitcoinlib and mempool.space API

### WARNING

⚠️ **EDUCATIONAL USE ONLY. DO NOT USE WITH REAL MAINNET FUNDS.**
- This script handles RAW PRIVATE KEYS (WIF format). Keep your environment secure.
- Default network is **mainnet**. Only use with testnet4 for testing.
- Never use with meaningful value on mainnet.

### 1. Install dependencies

From the project folder (`\MempoolGhost`):

```bash
py -m pip install -r requirements.txt
```

You'll need Python 3.9+ and internet access (for `mempool.space` and broadcast APIs).

### 2. Run the tool (interactive mode)

From the same folder:

```bash
python script.py
```

The script will ask for:

- **Private Key (WIF format)**: Your Bitcoin private key in WIF format (or xprv for HD keys)
- **Target Bitcoin address**: The recipient address
- **Amount to send (BTC)**: Amount in Bitcoin (e.g., 0.0001)
- **Use TESTNET4? (y/N, default n)**: Press Enter or 'n' for mainnet, 'y' for testnet4
- **Low-fee absolute amount in sats**: Total fee in satoshis (default: 15 sats)
- **Cancel fee rate in sat/vB**: Fee rate for the cancel transaction (default: 20.0 sat/vB)

After the low-fee transaction is broadcast, you'll be prompted to press Enter to build and broadcast the cancel (RBF double-spend) transaction.

### 3. CLI flags (optional)

You can use CLI flags to set defaults before entering interactive mode:

- `--mainnet` or `--no-testnet` – use Bitcoin mainnet (default)
- `--testnet` – use Bitcoin testnet4
- `--low-fee <sats>` – set absolute low fee in satoshis (default: 15)
- `--cancel-rate <rate>` – set cancel fee rate in sat/vB (default: 20.0)

Examples:

```bash
# Use testnet4 with custom fees
python script.py --testnet --low-fee 10 --cancel-rate 30

# Use mainnet (default)
python script.py --mainnet
```

The script will still enter interactive mode, but the flags influence the defaults.

### How it works

1. **Low-fee transaction**: Creates a transaction with a very low absolute fee (default 15 sats), which will sit in the mempool for hours without confirmation
2. **RBF enabled**: All inputs use RBF sequence numbers (`0xfffffffd`), allowing the transaction to be replaced
3. **Cancel transaction**: Uses the exact same inputs as the original transaction but with a much higher fee rate, causing miners to prefer it over the original
4. **Double-spend**: The cancel transaction is a valid double-spend that replaces the original low-fee transaction

### Technical details

- Uses `bitcoinlib` for key management and transaction construction
- Fetches UTXOs via bitcoinlib wallet API and falls back to mempool.space API
- Broadcasts to multiple endpoints: mempool.space, blockstream.info, and blockcypher.com
- Supports native SegWit (P2WPKH) addresses
- Automatically handles dust outputs (folds small change into fee if below 546 sats)

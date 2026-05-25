# DMA Benchmark Tool v1.3.0

A terminal-based interactive benchmark for DMA / PCIe memory cards.
Works in **simulation mode** (no hardware) or with real DMA hardware via LeechCore.

---

## Quick Start (Windows)

1. **Install Python 3.10+** from https://python.org  
   ✅ Check "Add Python to PATH" during setup.

2. Double-click **`setup.bat`** — installs all dependencies.

3. Double-click **`dma_benchmark.bat`** — launches the tool.

---

## What It Tests

| Test | What It Measures |
|------|-----------------|
| Sequential Read | Sustained memory read bandwidth (MB/s) |
| Sequential Write | Sustained memory write bandwidth (MB/s) |
| Latency | Min / Avg / P50 / P95 / P99 / Max per-read latency (ns/µs) |
| Chunk Sweep | Throughput across 7 different transfer sizes (4B → 1MB) |
| Scatter Read | Random-access IOPS and bandwidth |
| Integrity Check | Write-then-read verification pass/fail rate |

---

## Device Modes

| Mode | When to Use |
|------|-------------|
| **Simulation** | No hardware — great for testing the UI and understanding the tool |
| **USB3380** | PCILeech-compatible USB 3380 dongle |
| **FPGA** | Screamer/35T/75T FPGA cards over PCIe |
| **RAWTCP** | Remote DMA over TCP (e.g. `RAWTCP:ip=192.168.1.5,port=6789`) |
| **Windows Physical Memory** | Direct `\\.\PhysicalMemory` — requires Admin, read-only |

---

## Real DMA Hardware (LeechCore)

Install the optional binding:

```
pip install leechcorepyc
```

Then select mode 2, 3, or 4 and enter your device string.  
See https://github.com/ufrisk/LeechCore/wiki for device strings.

---

## Output

- Results print to terminal after each test.
- Select **Save results** to export `dma_results.json` in the same folder.

---

## Requirements

- Python 3.10+
- `rich` (UI)
- `psutil` (system info, optional)
- `leechcorepyc` (real DMA hardware, optional)

---

## Notes

- Run **as Administrator** on Windows for physical memory access modes.
- Simulation mode reads/writes to a 128 MB in-process buffer — no real hardware needed.
- Results will vary depending on CPU, RAM speed, and PCIe bandwidth of your card.

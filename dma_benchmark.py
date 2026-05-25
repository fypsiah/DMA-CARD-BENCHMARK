"""
DMA Card Benchmark Tool
========================
Interactive benchmarking suite for DMA/PCIe memory cards.
Supports: PCILeech (FTDI/USB3380/SP605/PCIe), raw memory access, and simulation mode.

Requirements: pip install rich psutil
Optional:     pip install leechcorepyc   (for real DMA hardware)
"""

import sys
import time
import os
import struct
import random
import ctypes
import threading
import json
import platform
from datetime import datetime
from pathlib import Path

try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.progress import Progress, BarColumn, TextColumn, TimeRemainingColumn, SpinnerColumn
    from rich.layout import Layout
    from rich.live import Live
    from rich.prompt import Prompt, Confirm
    from rich.text import Text
    from rich import box
    from rich.columns import Columns
    from rich.align import Align
    from rich.rule import Rule
    from rich.style import Style
except ImportError:
    print("[ERROR] 'rich' is not installed. Run: pip install rich")
    sys.exit(1)

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

# Try importing leechcorepyc for real DMA hardware
try:
    import leechcorepyc as lc
    HAS_LEECH = True
except ImportError:
    HAS_LEECH = False

console = Console()

VERSION = "1.3.0"
BANNER = r"""
  ██████╗ ███╗   ███╗ █████╗     ██████╗ ███████╗███╗   ██╗ ██████╗██╗  ██╗
  ██╔══██╗████╗ ████║██╔══██╗    ██╔══██╗██╔════╝████╗  ██║██╔════╝██║  ██║
  ██║  ██║██╔████╔██║███████║    ██████╔╝█████╗  ██╔██╗ ██║██║     ███████║
  ██║  ██║██║╚██╔╝██║██╔══██║    ██╔══██╗██╔══╝  ██║╚██╗██║██║     ██╔══██║
  ██████╔╝██║ ╚═╝ ██║██║  ██║    ██████╔╝███████╗██║ ╚████║╚██████╗██║  ██║
  ╚═════╝ ╚═╝     ╚═╝╚═╝  ╚═╝    ╚═════╝ ╚══════╝╚═╝  ╚═══╝ ╚═════╝╚═╝  ╚═╝
"""

# ─────────────────────────────────────────────────────────────
#  CONFIG
# ─────────────────────────────────────────────────────────────
DEFAULT_TARGET_PA  = 0x1000         # default physical address to start reads
DEFAULT_READ_SIZE  = 4 * 1024 * 1024  # 4 MB per burst
CHUNK_SIZES        = [4, 64, 256, 1024, 4096, 65536, 1048576]  # bytes
LATENCY_ITERS      = 500
THROUGHPUT_SECONDS = 5
SCATTER_RANGES     = 16

RESULT_FILE = Path("dma_results.json")


# ─────────────────────────────────────────────────────────────
#  DMA DEVICE ABSTRACTION
# ─────────────────────────────────────────────────────────────
class DMADevice:
    """Wraps leechcorepyc or falls back to a simulation / Windows physical-memory driver."""

    def __init__(self, device_str: str = ""):
        self.device_str = device_str
        self.handle = None
        self.mode = "simulation"
        self._sim_buf = bytearray(os.urandom(128 * 1024 * 1024))  # 128 MB fake memory

    def open(self) -> bool:
        if HAS_LEECH and self.device_str:
            try:
                self.handle = lc.LcCreate(self.device_str)
                self.mode = "leechcore"
                return True
            except Exception as e:
                console.print(f"[yellow]LeechCore open failed:[/] {e}")
        # Try Windows raw physical memory (admin only)
        if platform.system() == "Windows":
            try:
                self.handle = open(r"\\.\PhysicalMemory", "rb")
                self.mode = "winphys"
                return True
            except Exception:
                pass
        self.mode = "simulation"
        return False   # simulation is always available

    def read(self, pa: int, size: int) -> bytes | None:
        if self.mode == "leechcore" and self.handle:
            try:
                return lc.LcRead(self.handle, pa, size)
            except Exception:
                return None
        if self.mode == "winphys" and self.handle:
            try:
                self.handle.seek(pa)
                return self.handle.read(size)
            except Exception:
                return None
        # simulation
        start = pa % len(self._sim_buf)
        end   = min(start + size, len(self._sim_buf))
        chunk = self._sim_buf[start:end]
        if len(chunk) < size:
            chunk += self._sim_buf[:(size - len(chunk))]
        return bytes(chunk[:size])

    def write(self, pa: int, data: bytes) -> bool:
        if self.mode == "leechcore" and self.handle:
            try:
                lc.LcWrite(self.handle, pa, data)
                return True
            except Exception:
                return False
        if self.mode == "simulation":
            start = pa % len(self._sim_buf)
            end   = min(start + len(data), len(self._sim_buf))
            self._sim_buf[start:end] = data[:end - start]
            return True
        return False

    def close(self):
        if self.handle:
            try:
                self.handle.close()
            except Exception:
                pass
            self.handle = None


# ─────────────────────────────────────────────────────────────
#  BENCHMARK TESTS
# ─────────────────────────────────────────────────────────────

def _fmt_speed(bps: float) -> str:
    if bps >= 1e9:
        return f"{bps/1e9:.2f} GB/s"
    if bps >= 1e6:
        return f"{bps/1e6:.2f} MB/s"
    if bps >= 1e3:
        return f"{bps/1e3:.2f} KB/s"
    return f"{bps:.2f} B/s"

def _fmt_lat(ns: float) -> str:
    if ns >= 1_000_000:
        return f"{ns/1_000_000:.2f} ms"
    if ns >= 1_000:
        return f"{ns/1_000:.2f} µs"
    return f"{ns:.2f} ns"


class BenchmarkSuite:
    def __init__(self, device: DMADevice, base_pa: int = DEFAULT_TARGET_PA):
        self.dev = device
        self.base_pa = base_pa
        self.results: dict = {}

    # ── 1. Sequential Read Throughput ────────────────────────
    def sequential_read(self, duration_s: int = THROUGHPUT_SECONDS) -> dict:
        console.print(Rule("[bold cyan]Sequential Read Throughput[/]"))
        chunk = 1 * 1024 * 1024   # 1 MB chunks
        total_bytes = 0
        errors = 0
        t_start = time.perf_counter()
        t_end   = t_start + duration_s
        pa      = self.base_pa

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[cyan]{task.fields[speed]}"),
            TimeRemainingColumn(),
            console=console,
        ) as prog:
            task = prog.add_task("Reading…", total=duration_s, speed="─")
            while time.perf_counter() < t_end:
                data = self.dev.read(pa, chunk)
                elapsed = time.perf_counter() - t_start
                prog.update(task, completed=min(elapsed, duration_s))
                if data:
                    total_bytes += len(data)
                    pa += chunk
                else:
                    errors += 1
                bps = total_bytes / max(elapsed, 1e-9)
                prog.update(task, speed=_fmt_speed(bps))

        elapsed = time.perf_counter() - t_start
        bps     = total_bytes / elapsed
        r = {"total_bytes": total_bytes, "elapsed_s": round(elapsed, 3),
             "speed_mbps": round(bps / 1e6, 2), "errors": errors}
        self.results["sequential_read"] = r
        return r

    # ── 2. Sequential Write Throughput ───────────────────────
    def sequential_write(self, duration_s: int = THROUGHPUT_SECONDS) -> dict:
        console.print(Rule("[bold cyan]Sequential Write Throughput[/]"))
        chunk_size = 1 * 1024 * 1024
        payload    = os.urandom(chunk_size)
        total_bytes = 0
        errors = 0
        t_start = time.perf_counter()
        t_end   = t_start + duration_s
        pa      = self.base_pa

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[cyan]{task.fields[speed]}"),
            TimeRemainingColumn(),
            console=console,
        ) as prog:
            task = prog.add_task("Writing…", total=duration_s, speed="─")
            while time.perf_counter() < t_end:
                ok = self.dev.write(pa, payload)
                elapsed = time.perf_counter() - t_start
                prog.update(task, completed=min(elapsed, duration_s))
                if ok:
                    total_bytes += chunk_size
                    pa += chunk_size
                else:
                    errors += 1
                bps = total_bytes / max(elapsed, 1e-9)
                prog.update(task, speed=_fmt_speed(bps))

        elapsed = time.perf_counter() - t_start
        bps     = total_bytes / elapsed
        r = {"total_bytes": total_bytes, "elapsed_s": round(elapsed, 3),
             "speed_mbps": round(bps / 1e6, 2), "errors": errors}
        self.results["sequential_write"] = r
        return r

    # ── 3. Latency (small random reads) ──────────────────────
    def latency_test(self, iters: int = LATENCY_ITERS) -> dict:
        console.print(Rule("[bold cyan]Latency Test (random 4-byte reads)[/]"))
        latencies = []
        mem_range = 32 * 1024 * 1024  # 32 MB range

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[cyan]{task.fields[lat]}"),
            console=console,
        ) as prog:
            task = prog.add_task(f"Running {iters} iterations…", total=iters, lat="─")
            for i in range(iters):
                offset = random.randint(0, mem_range - 4) & ~3
                pa = self.base_pa + offset
                t0 = time.perf_counter_ns()
                self.dev.read(pa, 4)
                t1 = time.perf_counter_ns()
                latencies.append(t1 - t0)
                prog.advance(task)
                if i % 50 == 0:
                    prog.update(task, lat=_fmt_lat(latencies[-1]))

        latencies.sort()
        n = len(latencies)
        avg  = sum(latencies) / n
        mn   = latencies[0]
        mx   = latencies[-1]
        p50  = latencies[int(n * 0.50)]
        p95  = latencies[int(n * 0.95)]
        p99  = latencies[int(n * 0.99)]

        r = {"iterations": n,
             "min_ns":  mn,   "max_ns":  mx,
             "avg_ns":  round(avg, 1),
             "p50_ns":  p50,  "p95_ns":  p95, "p99_ns": p99}
        self.results["latency"] = r
        return r

    # ── 4. Chunk-size Sweep ───────────────────────────────────
    def chunk_sweep(self) -> dict:
        console.print(Rule("[bold cyan]Chunk-Size Throughput Sweep[/]"))
        sweep = {}
        test_duration = 2  # seconds per chunk size

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[cyan]{task.fields[speed]}"),
            console=console,
        ) as prog:
            for cs in CHUNK_SIZES:
                label = f"{cs:>8,} B"
                total_b = 0
                t_end   = time.perf_counter() + test_duration
                task    = prog.add_task(f"Chunk {label}…", total=test_duration, speed="─")
                while time.perf_counter() < t_end:
                    data = self.dev.read(self.base_pa, cs)
                    if data:
                        total_b += len(data)
                    elapsed = test_duration - (t_end - time.perf_counter())
                    bps = total_b / max(elapsed, 1e-9)
                    prog.update(task, completed=min(elapsed, test_duration),
                                speed=_fmt_speed(bps))
                bps = total_b / test_duration
                sweep[cs] = round(bps / 1e6, 2)

        self.results["chunk_sweep"] = sweep
        return sweep

    # ── 5. Scatter Read ──────────────────────────────────────
    def scatter_read(self) -> dict:
        console.print(Rule("[bold cyan]Scatter / Random-Access Read[/]"))
        total_bytes = 0
        errors      = 0
        mem_range   = 64 * 1024 * 1024
        chunk       = 4096
        n_ops       = 1000

        t_start = time.perf_counter()
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[cyan]{task.fields[ops]} ops"),
            console=console,
        ) as prog:
            task = prog.add_task("Scatter reading…", total=n_ops, ops=0)
            for i in range(n_ops):
                pa   = self.base_pa + (random.randint(0, mem_range - chunk) & ~0xFFF)
                data = self.dev.read(pa, chunk)
                if data:
                    total_bytes += len(data)
                else:
                    errors += 1
                prog.advance(task)
                prog.update(task, ops=i + 1)

        elapsed = time.perf_counter() - t_start
        iops    = n_ops / elapsed
        r = {"ops": n_ops, "chunk_bytes": chunk,
             "total_bytes": total_bytes, "elapsed_s": round(elapsed, 3),
             "iops": round(iops, 1), "speed_mbps": round(total_bytes / elapsed / 1e6, 2),
             "errors": errors}
        self.results["scatter_read"] = r
        return r

    # ── 6. Read-Write Integrity ───────────────────────────────
    def integrity_test(self) -> dict:
        console.print(Rule("[bold cyan]Read-Write Integrity Check[/]"))
        passes = 0
        fails  = 0
        n      = 200
        sz     = 4096

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[cyan]{task.fields[status]}"),
            console=console,
        ) as prog:
            task = prog.add_task("Integrity…", total=n, status="─")
            for i in range(n):
                payload = os.urandom(sz)
                pa      = self.base_pa + (i * sz)
                self.dev.write(pa, payload)
                readback = self.dev.read(pa, sz)
                if readback == payload:
                    passes += 1
                else:
                    fails += 1
                prog.advance(task)
                prog.update(task, status=f"✓ {passes}  ✗ {fails}")

        pct = 100 * passes / n
        r = {"iterations": n, "passed": passes, "failed": fails,
             "pass_rate_pct": round(pct, 1)}
        self.results["integrity"] = r
        return r

    # ── 7. System info ───────────────────────────────────────
    @staticmethod
    def system_info() -> dict:
        info = {
            "os":        platform.system() + " " + platform.release(),
            "machine":   platform.machine(),
            "python":    platform.python_version(),
            "leechcore": HAS_LEECH,
        }
        if HAS_PSUTIL:
            vm = psutil.virtual_memory()
            info["ram_total_gb"] = round(vm.total / 1e9, 1)
            info["ram_avail_gb"] = round(vm.available / 1e9, 1)
            try:
                info["cpu"] = platform.processor() or "unknown"
                info["cpu_freq_mhz"] = round(psutil.cpu_freq().current, 0) if psutil.cpu_freq() else "N/A"
                info["cpu_cores"] = psutil.cpu_count(logical=False)
                info["cpu_threads"] = psutil.cpu_count(logical=True)
            except Exception:
                pass
        return info


# ─────────────────────────────────────────────────────────────
#  DISPLAY HELPERS
# ─────────────────────────────────────────────────────────────

def show_banner():
    console.print(f"[bold cyan]{BANNER}[/]")
    console.print(
        Align.center(
            f"[bold white]v{VERSION}[/]  •  "
            f"[green]LeechCore: {'✓ available' if HAS_LEECH else '✗ not installed'}[/]  •  "
            f"[yellow]psutil: {'✓' if HAS_PSUTIL else '✗'}[/]"
        )
    )
    console.print()


def show_system_info(info: dict):
    t = Table(title="System Information", box=box.ROUNDED, border_style="cyan",
              show_header=False, padding=(0, 2))
    t.add_column("Key",   style="bold cyan",  no_wrap=True)
    t.add_column("Value", style="white")

    for k, v in info.items():
        key_fmt = k.replace("_", " ").title()
        if isinstance(v, bool):
            v_fmt = "[green]Yes[/]" if v else "[red]No[/]"
        else:
            v_fmt = str(v)
        t.add_row(key_fmt, v_fmt)
    console.print(t)
    console.print()


def show_results(results: dict):
    console.print(Rule("[bold magenta]─── Benchmark Results ───[/]"))

    # ── Sequential Read/Write
    for key, label in [("sequential_read", "Sequential Read"), ("sequential_write", "Sequential Write")]:
        if key in results:
            r = results[key]
            t = Table(title=label, box=box.SIMPLE_HEAD, border_style="magenta")
            t.add_column("Metric",  style="cyan")
            t.add_column("Value",   style="bold white")
            t.add_row("Speed",      f"[bold green]{r['speed_mbps']:.2f} MB/s[/]")
            t.add_row("Bytes Xfer", f"{r['total_bytes']:,} B  ({r['total_bytes']/1e6:.1f} MB)")
            t.add_row("Duration",   f"{r['elapsed_s']} s")
            t.add_row("Errors",     f"[red]{r['errors']}[/]" if r['errors'] else "[green]0[/]")
            console.print(t)

    # ── Latency
    if "latency" in results:
        r = results["latency"]
        t = Table(title="Latency (random 4-byte reads)", box=box.SIMPLE_HEAD, border_style="magenta")
        t.add_column("Percentile", style="cyan")
        t.add_column("Value",      style="bold white")
        t.add_row("Min",     _fmt_lat(r["min_ns"]))
        t.add_row("Avg",     _fmt_lat(r["avg_ns"]))
        t.add_row("P50",     _fmt_lat(r["p50_ns"]))
        t.add_row("P95",     _fmt_lat(r["p95_ns"]))
        t.add_row("P99",     _fmt_lat(r["p99_ns"]))
        t.add_row("Max",     _fmt_lat(r["max_ns"]))
        console.print(t)

    # ── Chunk Sweep
    if "chunk_sweep" in results:
        t = Table(title="Chunk-Size Sweep (MB/s)", box=box.SIMPLE_HEAD, border_style="magenta")
        t.add_column("Chunk Size", style="cyan",       justify="right")
        t.add_column("Speed",      style="bold white", justify="right")
        t.add_column("Bar",        style="green",      no_wrap=True)
        sweep = results["chunk_sweep"]
        max_v = max(sweep.values()) or 1
        for cs, mbps in sweep.items():
            bar = "█" * int(40 * mbps / max_v) + "░" * (40 - int(40 * mbps / max_v))
            if cs >= 1048576:
                lbl = f"{cs//1048576} MB"
            elif cs >= 1024:
                lbl = f"{cs//1024} KB"
            else:
                lbl = f"{cs} B"
            t.add_row(lbl, f"{mbps:.2f}", bar)
        console.print(t)

    # ── Scatter
    if "scatter_read" in results:
        r = results["scatter_read"]
        t = Table(title="Scatter / Random-Access Read", box=box.SIMPLE_HEAD, border_style="magenta")
        t.add_column("Metric", style="cyan")
        t.add_column("Value",  style="bold white")
        t.add_row("IOPS",        f"[bold green]{r['iops']:.0f}[/]")
        t.add_row("Speed",       f"{r['speed_mbps']:.2f} MB/s")
        t.add_row("Ops",         str(r["ops"]))
        t.add_row("Chunk",       f"{r['chunk_bytes']:,} B")
        t.add_row("Errors",      f"[red]{r['errors']}[/]" if r["errors"] else "[green]0[/]")
        console.print(t)

    # ── Integrity
    if "integrity" in results:
        r = results["integrity"]
        col = "green" if r["failed"] == 0 else "red"
        t = Table(title="Integrity Check", box=box.SIMPLE_HEAD, border_style="magenta")
        t.add_column("Metric",    style="cyan")
        t.add_column("Value",     style="bold white")
        t.add_row("Pass Rate",    f"[{col}]{r['pass_rate_pct']}%[/]")
        t.add_row("Passed",       f"[green]{r['passed']}[/]")
        t.add_row("Failed",       f"[red]{r['failed']}[/]" if r["failed"] else "[green]0[/]")
        console.print(t)

    console.print()


def save_results(results: dict, system_info: dict, device_mode: str):
    ts = datetime.now().isoformat()
    payload = {"timestamp": ts, "device_mode": device_mode,
               "system": system_info, "benchmarks": results}
    with open(RESULT_FILE, "w") as f:
        json.dump(payload, f, indent=2)
    console.print(f"[bold green]Results saved →[/] [cyan]{RESULT_FILE.resolve()}[/]")


# ─────────────────────────────────────────────────────────────
#  INTERACTIVE MENU
# ─────────────────────────────────────────────────────────────

def pick_device() -> tuple[DMADevice, str]:
    console.print(Panel(
        "[bold]Device / Connection Mode[/]\n\n"
        "[cyan]1[/]  Simulation (no hardware — runs on system RAM, safe for testing)\n"
        "[cyan]2[/]  PCILeech USB3380  (e.g. [bold]USB3380[/] or [bold]RAWTCP:ip=192.168.0.1,port=6789[/])\n"
        "[cyan]3[/]  PCILeech FPGA     (e.g. [bold]FPGA[/] or [bold]FPGA:dev=0[/])\n"
        "[cyan]4[/]  Custom LeechCore  (manual device string)\n"
        "[cyan]5[/]  Windows Physical Memory (admin, read-only)",
        title="[bold cyan]Select Device[/]", border_style="cyan"
    ))

    choice = Prompt.ask("[bold]Choice[/]", choices=["1","2","3","4","5"], default="1")
    dev_str = ""

    if choice == "1":
        dev_str = ""
    elif choice == "2":
        dev_str = Prompt.ask("[bold]Device string[/]", default="USB3380")
    elif choice == "3":
        dev_str = Prompt.ask("[bold]Device string[/]", default="FPGA")
    elif choice == "4":
        dev_str = Prompt.ask("[bold]Custom device string[/]")
    elif choice == "5":
        dev_str = ""

    device = DMADevice(dev_str)
    ok = device.open()

    if choice == "5" and device.mode != "winphys":
        console.print("[red]Could not open \\\\PhysicalMemory. Try running as Administrator.[/]")

    mode_label = {
        "leechcore": f"[green]LeechCore ({dev_str})[/]",
        "winphys":   "[yellow]Windows Physical Memory[/]",
        "simulation":"[cyan]Simulation[/]",
    }.get(device.mode, device.mode)

    console.print(f"\nDevice mode: {mode_label}\n")
    return device, device.mode


def main_menu(suite: BenchmarkSuite) -> str:
    console.print(Panel(
        "[bold white]Select a benchmark or action:[/]\n\n"
        "[cyan] 1[/]  Sequential Read Throughput\n"
        "[cyan] 2[/]  Sequential Write Throughput\n"
        "[cyan] 3[/]  Latency Test (random small reads)\n"
        "[cyan] 4[/]  Chunk-Size Sweep\n"
        "[cyan] 5[/]  Scatter / Random-Access Read\n"
        "[cyan] 6[/]  Read-Write Integrity Check\n"
        "[cyan] 7[/]  [bold]Full Suite[/] (all of the above)\n"
        "[cyan] 8[/]  View / re-print last results\n"
        "[cyan] 9[/]  Save results to JSON\n"
        "[cyan] 0[/]  Exit",
        title="[bold magenta]DMA Benchmark Menu[/]", border_style="magenta"
    ))
    return Prompt.ask("[bold]Choice[/]", choices=[str(i) for i in range(10)], default="7")


# ─────────────────────────────────────────────────────────────
#  ENTRY POINT
# ─────────────────────────────────────────────────────────────

def main():
    console.clear()
    show_banner()

    sysinfo = BenchmarkSuite.system_info()
    show_system_info(sysinfo)

    base_pa_str = Prompt.ask(
        "[bold]Base physical address[/] (hex, e.g. 0x1000)",
        default="0x1000"
    )
    try:
        base_pa = int(base_pa_str, 16)
    except ValueError:
        base_pa = DEFAULT_TARGET_PA

    device, device_mode = pick_device()
    suite = BenchmarkSuite(device, base_pa)

    while True:
        console.print()
        choice = main_menu(suite)

        if choice == "0":
            device.close()
            console.print("[bold green]Bye![/]")
            break

        elif choice == "1":
            r = suite.sequential_read()
            console.print(f"\n[bold green]Read speed:[/] {r['speed_mbps']:.2f} MB/s  |  errors: {r['errors']}\n")

        elif choice == "2":
            r = suite.sequential_write()
            console.print(f"\n[bold green]Write speed:[/] {r['speed_mbps']:.2f} MB/s  |  errors: {r['errors']}\n")

        elif choice == "3":
            r = suite.latency_test()
            console.print(f"\n[bold green]Avg latency:[/] {_fmt_lat(r['avg_ns'])}  "
                          f"P99: {_fmt_lat(r['p99_ns'])}\n")

        elif choice == "4":
            r = suite.chunk_sweep()

        elif choice == "5":
            r = suite.scatter_read()
            console.print(f"\n[bold green]IOPS:[/] {r['iops']:.0f}  |  {r['speed_mbps']:.2f} MB/s\n")

        elif choice == "6":
            r = suite.integrity_test()
            if r["failed"] == 0:
                console.print("[bold green]All integrity checks passed.[/]")
            else:
                console.print(f"[bold red]{r['failed']} checks FAILED.[/]")

        elif choice == "7":
            console.print("\n[bold yellow]Running Full Suite — this will take ~30 seconds…[/]\n")
            suite.sequential_read()
            suite.sequential_write()
            suite.latency_test()
            suite.chunk_sweep()
            suite.scatter_read()
            suite.integrity_test()
            show_results(suite.results)
            if Confirm.ask("Save results to JSON?", default=True):
                save_results(suite.results, sysinfo, device_mode)

        elif choice == "8":
            if suite.results:
                show_results(suite.results)
            else:
                console.print("[yellow]No results yet — run a benchmark first.[/]")

        elif choice == "9":
            if suite.results:
                save_results(suite.results, sysinfo, device_mode)
            else:
                console.print("[yellow]No results to save yet.[/]")


if __name__ == "__main__":
    main()

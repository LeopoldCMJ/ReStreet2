"""What the compiler may use on this computer, for the game build (./restreet build) and the live compiles.

Linux reads /proc/cpuinfo; macOS asks sysctl (an Intel Mac lists AVX2, BMI1, BMI2 in machdep.cpu.leaf7_features, POPCNT in
machdep.cpu.features, LZCNT in machdep.cpu.extfeatures). An Apple Silicon Mac (arm64) gets no extra flags: the engine's vector code has
plain C++ paths for every SSE and AVX2 one. -ffp-contract=off always: the PS2's float results must not be fused (clang fuses by default on arm64).
"""
import platform
import subprocess
import sys
from pathlib import Path

WIDE = "-mavx2 -mbmi -mbmi2 -mlzcnt -mpopcnt "


def linux_has_wide(cpuinfo: str) -> bool:
    return all(f in cpuinfo for f in (" avx2", " bmi1", " bmi2", " abm", " popcnt"))


def mac_has_wide(sysctl: dict) -> bool:
    leaf7 = sysctl.get("machdep.cpu.leaf7_features", "").upper().split()
    feats = sysctl.get("machdep.cpu.features", "").upper().split()
    ext = sysctl.get("machdep.cpu.extfeatures", "").upper().split()
    return all(f in leaf7 for f in ("AVX2", "BMI1", "BMI2")) and "POPCNT" in feats and "LZCNT" in ext


def _sysctl(names):
    out = {}
    for n in names:
        try:
            out[n] = subprocess.run(["sysctl", "-n", n], capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            out[n] = ""
    return out


def flags(system: str = sys.platform, machine: str = platform.machine()) -> str:
    wide = False
    if machine in ("x86_64", "AMD64"):
        if system == "win32":  # PF_AVX2_INSTRUCTIONS_AVAILABLE (40); every AVX2 processor also has BMI1/2, LZCNT and POPCNT
            import ctypes
            wide = bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
        elif system == "darwin":
            wide = mac_has_wide(_sysctl(("machdep.cpu.leaf7_features", "machdep.cpu.features", "machdep.cpu.extfeatures")))
        else:
            try:
                wide = linux_has_wide(Path("/proc/cpuinfo").read_text())
            except OSError:
                wide = False
    return (WIDE if wide else "") + "-ffp-contract=off"


if __name__ == "__main__":
    print(flags())

# ==============================================================================
#  Script Name      : termux_patches.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Termux-only runtime workarounds, ported unchanged in
#                     behaviour from UVT v1.15.7: single-threaded math
#                     libraries, a stand-in multiprocessing SemLock, a silenced
#                     resource tracker and a lightweight numba shim.
#  Requirements     : Python 3.10+; only acts when running inside Termux
#  Associated Files : env.py (IS_TERMUX), __main__.py (calls apply() first)
# ==============================================================================
"""Termux runtime patches.

Android does not provide working POSIX semaphores and native Numba/llvmlite is
not available on Termux, so Whisper/PyTorch need these shims before they are
imported. apply() MUST run before anything imports torch, numpy or whisper.
Do not "clean this up" without reproducing the failure on a real device.
"""

import os
import sys
import types

_APPLIED = False


def _limit_math_threads():
    """Pin BLAS/OpenMP style libraries to one thread (avoids native deadlocks)."""
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
    os.environ["NUMEXPR_NUM_THREADS"] = "1"
    os.environ["JOBLIB_MULTIPROCESSING"] = "0"
    os.environ["LOKY_MAX_CPU_COUNT"] = "1"


class MockSemLock:
    """Stand-in for _multiprocessing.SemLock, which Android cannot provide."""

    SEM_VALUE_MAX = 2147483647

    def __init__(self, *args, **kwargs):
        self.handle = 1
        self.name = "mock_semlock"

    def acquire(self, *args, **kwargs):
        """Pretend the lock was taken."""
        return True

    def release(self, *args, **kwargs):
        """Pretend the lock was released."""

    def __enter__(self):
        return self

    def __exit__(self, *args, **kwargs):
        pass

    def _get_value(self):
        """Report a fixed value: Android forbids the real semaphore query."""
        return 1

    def _is_mine(self):
        """Claim ownership so release() never raises on Android."""
        return True


def _patch_multiprocessing():
    """Replace the semaphore and resource-tracker pieces that fail on Android."""
    import multiprocessing.spawn

    multiprocessing.spawn.get_command_line = lambda **kwds: ["true"]

    try:
        import _multiprocessing

        mock_mp = _multiprocessing
    except ImportError:
        mock_mp = types.ModuleType("_multiprocessing")
        sys.modules["_multiprocessing"] = mock_mp

    mock_mp.SemLock = MockSemLock
    mock_mp.sem_unlink = lambda *args: None
    mock_mp.flags = {}
    mock_mp.dict = {}

    try:
        import multiprocessing
        import multiprocessing.resource_tracker

        def dummy_tracker(*args, **kwargs):
            """No-op replacement for resource tracker calls."""

        multiprocessing.resource_tracker.register = dummy_tracker
        multiprocessing.resource_tracker.unregister = dummy_tracker
        multiprocessing.resource_tracker.getfd = dummy_tracker
        multiprocessing.resource_tracker.ensure_running = dummy_tracker
    except ImportError:
        pass


def _install_numba_shim():
    """Provide a pass-through numba module when the real one cannot be imported."""
    try:
        import numba  # noqa: F401  (only testing whether the real one works)
    except ImportError:
        mock_numba = types.ModuleType("numba")

        def dummy_jit(*args, **kwargs):
            """Decorator that returns the function untouched."""

            def decorator(func):
                """Return the function unchanged (a no-op stand-in decorator)."""
                return func

            if len(args) == 1 and callable(args[0]):
                return args[0]
            return decorator

        mock_numba.jit = dummy_jit
        mock_numba.njit = dummy_jit
        mock_numba.cfunc = dummy_jit
        mock_numba.prange = range
        sys.modules["numba"] = mock_numba


def apply(is_termux):
    """Apply every Termux workaround once. Does nothing on other platforms."""
    global _APPLIED
    if not is_termux or _APPLIED:
        return False
    _limit_math_threads()
    _patch_multiprocessing()
    _install_numba_shim()
    _APPLIED = True
    return True

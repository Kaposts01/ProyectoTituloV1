"""Windows worker gate and hard process limits; no scientific dependencies."""

import ctypes
import os
import subprocess
from ctypes import wintypes


def attach_job(pid, memory_mb):
    if os.name != "nt":
        raise ValueError("Ejecutor limitado a Windows; no ejecutar sin limites")

    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("flags", wintypes.DWORD), ("minimum", ctypes.c_size_t),
                    ("maximum", ctypes.c_size_t), ("active", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                    ("scheduling", wintypes.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in ("read_ops", "write_ops", "other_ops", "read", "write", "other")]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", IO), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    api.CreateJobObjectW.restype = wintypes.HANDLE
    api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    api.SetInformationJobObject.restype = wintypes.BOOL
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    api.AssignProcessToJobObject.restype = wintypes.BOOL
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.CloseHandle.restype = wintypes.BOOL
    job = api.CreateJobObjectW(None, None)
    if not job:
        raise OSError("No se pudo crear limite del proceso")
    try:
        limits = Extended()
        limits.basic.flags = 0x200 | 0x2000 | 0x8  # Job-wide committed memory and kill-on-close.
        # Budget includes venv redirector, Git and private-file ACL verification helpers.
        # Scientific estimators remain single-process; BLAS threads are capped separately.
        limits.basic.active = 8
        limits.job_memory = memory_mb * 1024 * 1024
        limits.process_memory = memory_mb * 1024 * 1024
        if not api.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise OSError("No se pudo configurar limite")
        process = api.OpenProcess(0x0100 | 0x0001, False, pid)  # SET_QUOTA | TERMINATE
        if not process:
            raise OSError("No se pudo abrir worker")
        try:
            if not api.AssignProcessToJobObject(job, process):
                raise OSError("No se pudo aislar worker")
        finally:
            api.CloseHandle(process)
    except BaseException:
        api.CloseHandle(job)
        raise
    return lambda: api.CloseHandle(job)


def run_limited(command, *, cwd, limits):
    """Child must wait for RUN on stdin before scientific imports or work."""
    if os.name != "nt":
        raise ValueError("Limites Windows requeridos")
    names = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA"}
    env = {k: v for k, v in os.environ.items() if k.upper() in names}
    env.update(PYTHONNOUSERSITE="1", PYTHONHASHSEED=str(limits["seed"]))
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env[name] = str(limits["max_threads"])
    worker = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    close_job = None
    try:
        close_job = attach_job(worker.pid, limits["max_memory_mb"])
        worker.communicate(b"RUN\n", timeout=limits["max_fit_seconds"])
        if worker.returncode:
            raise ValueError("Worker fallo; conserva el intento incompleto y revisa datos/limites en privado")
    finally:
        if close_job:
            close_job()
        if worker.poll() is None:
            worker.kill()
        worker.wait(timeout=10)

"""Run Django tests with process-level network, subprocess and credential guards."""
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
import threading


def blocked(*args, **kwargs):
    raise PermissionError("Network and child processes are disabled during automated tests")


def main(project, mode=None):
    # Django's test runner inserts the current working directory on sys.path
    # ahead of the project we just added. Run from the project itself so an
    # isolated git worktree imports its own apps instead of the main checkout's.
    os.chdir(project)
    targets = os.environ.get("GUARD_TEST_TARGETS", "trading portfolio").split()
    commands = {
        None: ["test", *targets],
        "check": ["check"],
        "migrations": ["makemigrations", "--check", "--dry-run", "--noinput"],
        "test": ["test", *targets, "-v", "1"],
    }
    if mode not in commands:
        raise ValueError("Unsupported check mode")
    for name in list(os.environ):
        if any(word in name.upper() for word in ("SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "KEY", "ACCOUNT")):
            os.environ.pop(name, None)
    os.environ.update({name: "offline-test-only" for name in (
        "SNAPTRADE_CLIENT_SECRET", "SNAPTRADE_CLIENT_ID", "MASSIVE_API_KEY",
        "APCA_API_KEY_ID", "APCA_API_SECRET_KEY", "ALPACA_API_KEY", "ALPACA_SECRET_KEY")})
    os.environ.update(USE_SQLITE="1", DATABASE_URL="")

    import decouple
    decouple.config = decouple.Config(decouple.RepositoryEmpty())
    original_connect = socket.socket.connect
    original_socketpair = socket.socketpair
    local = threading.local()

    def guarded_connect(sock, address):
        if getattr(local, "creating_socketpair", False) and isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return original_connect(sock, address)
        return blocked()

    def guarded_socketpair(*args, **kwargs):
        previous = getattr(local, "creating_socketpair", False)
        local.creating_socketpair = True
        try:
            return original_socketpair(*args, **kwargs)
        finally:
            local.creating_socketpair = previous

    socket.socket.connect = guarded_connect
    socket.socketpair = guarded_socketpair
    for name in ("connect_ex", "sendto", "sendmsg"):
        if hasattr(socket.socket, name):
            setattr(socket.socket, name, blocked)
    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo"):
        setattr(socket, name, blocked)
    # Force-load asyncio's platform event loop modules before we replace
    # subprocess.Popen. On Windows Python 3.11+, asyncio.windows_utils defines
    # ``class Popen(subprocess.Popen)``; if subprocess.Popen has already been
    # swapped for a guard class, that subclass definition raises
    # "TypeError: function() argument 'code' must be code, not str".
    try:
        import asyncio.windows_utils  # noqa: F401
        import asyncio.windows_events  # noqa: F401
    except ImportError:
        pass
    def is_lock_probe(command):
        """Allow the one legitimate child process: a cross-process lock probe.

        The rebalance lock exists to exclude a *separate OS process*, so the
        regression test for it must spawn one. Only that exact shape is
        permitted; every other child process is still blocked.
        """
        if not isinstance(command, (list, tuple)) or len(command) < 3:
            return False
        if os.path.normcase(os.path.abspath(str(command[0]))) != os.path.normcase(os.path.abspath(sys.executable)):
            return False
        if str(command[1]) != "-c":
            return False
        script = str(command[2])
        return ("process_lock.py" in script
                and "InterProcessLock" in script
                and "acquire()" in script)

    def is_runtime_cleanup_probe(command):
        """Allow the runtime-dir exit-hook probe used by #200's regression test.

        It imports the test settings in a child interpreter and exits to prove
        the runtime directory is reclaimed. It makes no network calls; the
        sentinel keeps the exemption scoped to that exact snippet.
        """
        if not isinstance(command, (list, tuple)) or len(command) != 3:
            return False
        if os.path.normcase(os.path.abspath(str(command[0]))) != os.path.normcase(os.path.abspath(sys.executable)):
            return False
        if str(command[1]) != "-c":
            return False
        return "TESTING must be detected from argv" in str(command[2])

    class GuardedPopen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            command = args[0] if args else kwargs.get("args")
            if is_lock_probe(command) or is_runtime_cleanup_probe(command):
                super().__init__(*args, **kwargs)
                return
            blocked()
    subprocess.Popen = GuardedPopen
    for name in dir(os):
        if name in ("system", "popen", "startfile") or name.startswith(("exec", "spawn", "posix_spawn")):
            setattr(os, name, blocked)

    with tempfile.TemporaryDirectory(prefix="opencode-tests-") as temp:
        os.environ["SQLITE_PATH"] = str(Path(temp) / "db.sqlite3")
        sys.path.insert(0, project)
        sys.argv = [str(Path(project) / "manage.py"), *commands[mode]]
        runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit("Usage: offline_test_guard.py PROJECT [check|test]")
    main(str(Path(sys.argv[1]).resolve()), sys.argv[2] if len(sys.argv) == 3 else None)
